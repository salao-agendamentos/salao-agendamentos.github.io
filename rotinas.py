#!/usr/bin/env python3
"""Rotinas do Agenda Salão, rodadas pelo GitHub Actions junto com os lembretes.

  1. Assinaturas: cria a que faltar e respeita teste/vencimento.
  2. Pix: gera a cobrança (Mercado Pago), confere o pagamento e libera o salão.
  3. Resumo para o painel admin.html.
  4. Cópia de segurança diária, criptografada, para o seu e-mail.

Cada parte só liga se os segredos dela existirem. Os logs são PÚBLICOS: nunca imprimir dados pessoais.
"""
import base64
import gzip
import json
import os
import sys
import uuid
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr

import requests
from firebase_admin import auth, firestore
from google.cloud.firestore_v1 import FieldFilter

import send_reminders as sr

DIA = 86400000
MP_TOKEN = os.environ.get("MP_ACCESS_TOKEN", "").strip()
BACKUP_SENHA = os.environ.get("BACKUP_SENHA", "").strip()
BACKUP_EMAIL = os.environ.get("BACKUP_EMAIL", "").strip() or sr.SMTP_USER
# Conta criada antes desta data não é cortada sozinha: fica como "definir" até você decidir no painel
INICIO_CONTROLE = datetime.strptime(os.environ.get("INICIO_CONTROLE") or "2026-12-29", "%Y-%m-%d").replace(tzinfo=sr.TZ)
MP_API = "https://api.mercadopago.com/v1/payments"


def agora_ms():
    return int(datetime.now(sr.TZ).timestamp() * 1000)


# ---------------- 1. assinaturas ----------------
def completar_assinaturas(db, ids, assin, agora):
    for sid in ids:
        if sid in assin:
            continue
        try:
            criado = auth.get_user(sid).user_metadata.creation_timestamp or agora
        except auth.UserNotFoundError:
            continue
        if criado >= INICIO_CONTROLE.timestamp() * 1000:
            d = {"plano": "teste", "ativo": True, "criadoMs": criado, "validadeMs": criado + 14 * DIA}
        else:
            d = {"plano": "definir", "ativo": True, "criadoMs": criado, "validadeMs": 0}
        db.collection("assinaturas").document(sid).set(d)
        assin[sid] = d


# ---------------- 2. Pix ----------------
def mp(metodo, url, **kw):
    h = {"Authorization": f"Bearer {MP_TOKEN}", **kw.pop("headers", {})}
    resp = requests.request(metodo, url, headers=h, timeout=30, **kw)
    if resp.status_code >= 300:
        raise RuntimeError(f"Mercado Pago HTTP {resp.status_code}")
    return resp.json()


def preco_de(db, sid):
    """Valor definido no painel: o do salão ou, se não houver, o padrão. Sem valor, não cobra."""
    for doc in (sid, "padrao"):
        v = (db.collection("precos").document(doc).get().to_dict() or {}).get("valor")
        if v:
            return round(float(v), 2)
    raise RuntimeError("mensalidade não definida no painel")


def criar_pix(db, sid, agora):
    preco = preco_de(db, sid)
    email = auth.get_user(sid).email
    expira = datetime.now(sr.TZ) + timedelta(days=10)
    p = mp("POST", MP_API, headers={"X-Idempotency-Key": str(uuid.uuid4())}, json={
        "transaction_amount": preco, "description": "Agenda Salão - mensalidade",
        "payment_method_id": "pix", "payer": {"email": email}, "external_reference": sid,
        "date_of_expiration": expira.isoformat(timespec="milliseconds")})
    t = p["point_of_interaction"]["transaction_data"]
    cob = {"paymentId": str(p["id"]), "status": "pendente", "valor": preco, "criadaMs": agora,
           "expiraMs": int(expira.timestamp() * 1000), "qr": t.get("qr_code", ""),
           "qrBase64": t.get("qr_code_base64", ""), "link": t.get("ticket_url", "")}
    db.collection("cobrancas").document(sid).set(cob)
    return cob, email


def avisar_cobranca(cob, email, a):
    venc = datetime.fromtimestamp((a.get("validadeMs") or agora_ms()) / 1000, tz=sr.TZ).strftime("%d/%m/%Y")
    teste = a.get("plano") == "teste"
    valor = f"R$ {cob['valor']:.2f}".replace(".", ",")
    m = EmailMessage()
    m["Subject"] = f"Agenda Salão: {'seu teste vai até' if teste else 'mensalidade com vencimento em'} {venc}"
    m["From"] = formataddr(("Agenda Salão", sr.SMTP_FROM))
    m["To"] = email
    abre = (f"Seu teste grátis do Agenda Salão vai até {venc}. Para continuar, pague a mensalidade de {valor}. "
            "Se não quiser seguir, é só ignorar este e-mail: nada será cobrado."
            if teste else f"A mensalidade do Agenda Salão, de {valor}, vence em {venc}.")
    m.set_content(f"Olá!\n\n{abre}\n\nPix copia e cola:\n{cob['qr']}\n\nOu abra: {cob['link']}\n\n"
                  "A liberação é automática e leva até 15 minutos depois do pagamento. "
                  f"O mesmo código está em Ajustes > Minha assinatura: {sr.SITE_URL}?entrar=1\n")
    sr.smtp_send(m)


@firestore.transactional
def _creditar(tx, ref_assin, ref_pag, ref_cob, valor, agora):
    if ref_pag.get(transaction=tx).exists:          # já creditado: não soma de novo
        tx.update(ref_cob, {"status": "pago"})
        return False
    a = ref_assin.get(transaction=tx).to_dict() or {}
    base = max(agora, a.get("validadeMs") or 0)
    tx.set(ref_assin, {"plano": "mensal", "ativo": True, "validadeMs": base + 30 * DIA}, merge=True)
    tx.set(ref_pag, {"valor": valor, "em": agora, "origem": "pix"})
    tx.update(ref_cob, {"status": "pago"})
    return True


def conferir_pagamentos(db, agora):
    pagos = 0
    for doc in db.collection("cobrancas").where(filter=FieldFilter("status", "==", "pendente")).stream():
        c = doc.to_dict()
        p = mp("GET", f"{MP_API}/{c['paymentId']}")
        if p.get("status") == "approved" and p.get("external_reference") == doc.id \
                and float(p.get("transaction_amount") or 0) >= float(c["valor"]) - 0.001:
            ra = db.collection("assinaturas").document(doc.id)
            pagos += _creditar(db.transaction(), ra, ra.collection("pagamentos").document(c["paymentId"]),
                               doc.reference, c["valor"], agora)
        elif p.get("status") in ("cancelled", "rejected") or c.get("expiraMs", 0) < agora - DIA:
            doc.reference.update({"status": "expirado"})
    return pagos


def precisa_cobrar(a, cob, agora):
    if a.get("ativo") is False or a.get("plano") not in ("teste", "mensal") or not a.get("validadeMs"):
        return False
    if cob and cob.get("status") == "pendente" and cob.get("expiraMs", 0) > agora:
        return False
    return -15 * DIA < a["validadeMs"] - agora <= 5 * DIA


def cobrar(db, assin, agora, varredura):
    feitas = 0
    pedidos = {d.id for d in db.collection("pedidosPix").stream()}
    alvos = set(pedidos) | (set(assin) if varredura else set())
    for sid in alvos:
        a = assin.get(sid) or (db.collection("assinaturas").document(sid).get().to_dict() or {})
        cob = db.collection("cobrancas").document(sid).get().to_dict() if (sid in pedidos or precisa_cobrar(a, None, agora)) else None
        pendente = cob and cob.get("status") == "pendente" and cob.get("expiraMs", 0) > agora
        if precisa_cobrar(a, cob, agora) or (sid in pedidos and not pendente):
            nova, email = criar_pix(db, sid, agora)
            feitas += 1
            if sid not in pedidos:
                avisar_cobranca(nova, email, a)
        if sid in pedidos:
            db.collection("pedidosPix").document(sid).delete()
    return feitas


# ---------------- 3. resumo do painel ----------------
def resumo(db, ids, agora):
    corte = datetime.fromtimestamp((agora - 30 * DIA) / 1000, tz=sr.TZ).strftime("%Y-%m-%d")
    for sid in ids:
        cfg = ((db.collection("saloes").document(sid).collection("config").document("main").get().to_dict() or {}).get("config") or {})
        try:
            u = auth.get_user(sid)
        except auth.UserNotFoundError:
            continue
        n = db.collection("saloes").document(sid).collection("agendamentos") \
            .where(filter=FieldFilter("data", ">=", corte)).count().get()[0][0].value
        db.collection("admin_saloes").document(sid).set({
            "nome": sr.texto_limpo(cfg.get("nomeSalao")) or "(sem nome)", "email": u.email,
            "criadoMs": u.user_metadata.creation_timestamp, "ultimoAcessoMs": u.user_metadata.last_sign_in_timestamp,
            "agendamentos30d": int(n), "atualizadoMs": agora})


# ---------------- 4. cópia de segurança ----------------
def _chave(senha, sal):
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return base64.urlsafe_b64encode(Scrypt(salt=sal, length=32, n=2**15, r=8, p=1).derive(senha.encode()))


def cifrar(dados, senha):
    from cryptography.fernet import Fernet
    sal = os.urandom(16)
    return b"AGSL1" + sal + Fernet(_chave(senha, sal)).encrypt(gzip.compress(dados))


def decifrar(blob, senha):
    from cryptography.fernet import Fernet
    if blob[:5] != b"AGSL1":
        raise ValueError("Este arquivo não é uma cópia do Agenda Salão")
    return gzip.decompress(Fernet(_chave(senha, blob[5:21])).decrypt(blob[21:]))


def exportar(db, ids):
    """{caminho do documento: conteúdo}. 'ocupados' fica fora: é refeito a partir dos agendamentos."""
    out = {}
    for col in ("assinaturas", "admins", "cobrancas", "clientes", "precos"):
        for d in db.collection(col).stream():
            out[f"{col}/{d.id}"] = d.to_dict()
    for sid in ids:
        for sub in ("config", "agendamentos"):
            for d in db.collection("saloes").document(sid).collection(sub).stream():
                out[f"saloes/{sid}/{sub}/{d.id}"] = d.to_dict()
        for d in db.collection("assinaturas").document(sid).collection("pagamentos").stream():
            out[f"assinaturas/{sid}/pagamentos/{d.id}"] = d.to_dict()
    return out


def fazer_backup(db, ids):
    dados = exportar(db, ids)
    blob = cifrar(json.dumps(dados, ensure_ascii=False, default=str).encode(), BACKUP_SENHA)
    if len(blob) > 17_000_000:      # limite de anexo do Gmail (25 MB já codificado)
        raise RuntimeError("cópia grande demais para e-mail")
    hoje = datetime.now(sr.TZ).strftime("%Y-%m-%d")
    m = EmailMessage()
    m["Subject"] = f"[Backup Agenda Salão] {hoje}"
    m["From"] = formataddr(("Agenda Salão", sr.SMTP_FROM))
    m["To"] = BACKUP_EMAIL
    m.set_content(f"Cópia de segurança de {hoje}, com {len(dados)} registros.\n"
                  "O arquivo é criptografado e só abre com a senha BACKUP_SENHA. Guarde este e-mail.\n")
    m.add_attachment(blob, maintype="application", subtype="octet-stream", filename=f"agenda-salao-{hoje}.backup")
    sr.smtp_send(m)
    return len(dados)


# ---------------- execução ----------------
def main():
    db = sr.init_firestore()
    agora = agora_ms()
    ref = db.collection("sistema").document("robo")
    est = ref.get().to_dict() or {}
    novo, falhas = {"ultimaMs": agora}, 0

    def parte(nome, f):
        nonlocal falhas
        try:
            r = f()
            print(f"[OK] {nome}" + (f": {r}" if isinstance(r, int) else ""))
            return True
        except Exception as ex:
            falhas += 1
            print(f"[ERRO] {nome} -> {type(ex).__name__}")
            return False

    varredura = agora - est.get("varreduraMs", 0) > 55 * 60000      # varre tudo 1x por hora (economiza a cota)
    diario = agora - est.get("resumoMs", 0) > 20 * 3600000
    backup = BACKUP_SENHA and agora - est.get("backupMs", 0) > 20 * 3600000 and datetime.now(sr.TZ).hour >= 3
    ids, assin = [], {}
    if varredura or diario or backup:
        ids = [d.id for d in db.collection("saloes").list_documents()]
        assin = {d.id: d.to_dict() for d in db.collection("assinaturas").stream()}
        if parte("assinaturas", lambda: completar_assinaturas(db, ids, assin, agora)):
            novo["varreduraMs"] = agora
    if MP_TOKEN:
        if parte("pagamentos conferidos", lambda: conferir_pagamentos(db, agora)):
            if varredura:                                          # reflete quem acabou de pagar
                assin = {d.id: d.to_dict() for d in db.collection("assinaturas").stream()}
            parte("cobranças geradas", lambda: cobrar(db, assin, agora, varredura))
    if diario and parte("resumo do painel", lambda: resumo(db, ids, agora)):
        novo["resumoMs"] = agora
    if backup and parte("cópia de segurança (registros)", lambda: fazer_backup(db, ids)):
        novo["backupMs"] = agora
    novo.update({"falhas": falhas, "pixLigado": bool(MP_TOKEN), "backupLigado": bool(BACKUP_SENHA)})
    ref.set(novo, merge=True)
    if falhas:
        sys.exit(1)


if __name__ == "__main__":
    main()
