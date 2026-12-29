#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Envio automático de lembretes por e-mail (≈1h antes do compromisso)
para o sistema de agendamentos do salão (Firebase / Firestore).

Como funciona:
  1. Conecta no Firestore usando uma conta de serviço (Admin SDK).
  2. Lê os agendamentos com status 'agendado'.
  3. Para cada um que começa dentro da próxima 1 hora, ainda NÃO foi
     lembrado e tem e-mail, dispara o lembrete.
  4. Marca o agendamento com reminded=true para nunca enviar duas vezes.

Foi feito para rodar de tempos em tempos (ex.: a cada 15 min) num "cron",
como o GitHub Actions. Não precisa ficar ligado o tempo todo.
"""

import html as html_lib
import os
import re
import sys
import json
import smtplib
from string import Template
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
from email.utils import formataddr
from zoneinfo import ZoneInfo

import firebase_admin
from firebase_admin import auth, credentials, firestore, messaging
from google.cloud.firestore_v1 import FieldFilter


# ===================== CONFIGURAÇÃO (variáveis de ambiente) =====================
TZ           = ZoneInfo(os.environ.get("SALON_TZ", "America/Sao_Paulo"))
LEAD_MINUTES = int(os.environ.get("LEAD_MINUTES", "60"))   # avisar com quanto tempo de antecedência
SALON_ID     = os.environ.get("SALON_ID", "").strip()      # vazio = processa TODOS os salões
SALON_NAME_FALLBACK = os.environ.get("SALON_NAME", "Nosso salão")

SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
SMTP_FROM = os.environ.get("SMTP_FROM", SMTP_USER)
FROM_NAME = os.environ.get("FROM_NAME", "")                # nome amigável do remetente (opcional)

# DRY_RUN=1 -> só mostra o que faria, não envia nem marca nada (ótimo para testar)
SITE_URL = os.environ.get("SITE_URL", "").strip() or "https://salao-agendamentos.github.io/"

DRY_RUN = os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")

EMAIL_RE = re.compile(r"^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$")

DIAS_SEMANA = ["segunda-feira", "terça-feira", "quarta-feira",
               "quinta-feira", "sexta-feira", "sábado", "domingo"]


# ===================== FIREBASE =====================
def init_firestore():
    """Inicializa o Admin SDK. Aceita a chave via JSON (env) ou via arquivo."""
    raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
    if raw:
        cred = credentials.Certificate(json.loads(raw))
    else:
        path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
        if path and os.path.exists(path):
            cred = credentials.Certificate(path)
        else:
            sys.exit("ERRO: defina FIREBASE_SERVICE_ACCOUNT (conteúdo JSON da chave) "
                     "ou GOOGLE_APPLICATION_CREDENTIALS (caminho do arquivo).")
    firebase_admin.initialize_app(cred)
    return firestore.client()


def salon_ids(db):
    """Se SALON_ID estiver definido, usa só ele; senão, lista todos os salões."""
    if SALON_ID:
        return [SALON_ID]
    return [ref.id for ref in db.collection("saloes").list_documents()]


# ===================== AJUDANTES =====================
def appt_start_ms(appt):
    """
    Retorna o horário de início em milissegundos (epoch).
    Calcula por data ('AAAA-MM-DD') + inicio no fuso do salão; o startTs gravado
    pelo aparelho do cliente só é usado se faltar data (o fuso dele pode ser outro).
    """
    try:
        y, m, d = (int(x) for x in appt["data"].split("-"))
        base = datetime(y, m, d, 0, 0, tzinfo=TZ) + timedelta(minutes=int(appt["inicio"]))
        return int(base.timestamp() * 1000)
    except Exception:
        ts = appt.get("startTs")
        return int(ts) if isinstance(ts, (int, float)) and ts > 0 else None


def texto_limpo(v, limite=80):
    """Uma linha só, sem caracteres de controle: vem de formulário público."""
    return " ".join(str(v or "").split())[:limite]


# ===================== MONTAGEM DO E-MAIL =====================
HTML_TPL = Template("""\
<!DOCTYPE html>
<html lang="pt-BR">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;background:#fbf5f1;font-family:Arial,Helvetica,sans-serif;color:#46333b">
  <div style="max-width:480px;margin:0 auto;padding:24px">
    <div style="background:#ffffff;border:1px solid #eedfd8;border-radius:16px;overflow:hidden">
      <div style="height:5px;background:linear-gradient(90deg,#d68fa0,#c9a96a,#b89bb6,#d68fa0)"></div>
      <div style="padding:28px 26px">
        <p style="margin:0 0 4px;letter-spacing:2px;text-transform:uppercase;font-size:12px;color:#c0788a">Lembrete de horário</p>
        <h1 style="margin:0 0 16px;font-size:22px;color:#46333b">$salao</h1>
        <p style="margin:0 0 18px;font-size:15px;line-height:1.5">Olá, <strong>$primeiro_nome</strong>! $frase</p>
        <table style="width:100%;border-collapse:collapse;margin:0 0 18px">
          <tr>
            <td style="padding:9px 0;color:#9c8088;font-size:13px">Quando</td>
            <td style="padding:9px 0;text-align:right;font-weight:bold;font-size:15px">$dia_sem, $data_fmt</td>
          </tr>
          <tr>
            <td style="padding:9px 0;color:#9c8088;font-size:13px;border-top:1px solid #eedfd8">Horário</td>
            <td style="padding:9px 0;text-align:right;font-weight:bold;font-size:19px;color:#c0788a;border-top:1px solid #eedfd8">$hora</td>
          </tr>
          <tr>
            <td style="padding:9px 0;color:#9c8088;font-size:13px;border-top:1px solid #eedfd8">Serviço(s)</td>
            <td style="padding:9px 0;text-align:right;font-size:15px;border-top:1px solid #eedfd8">$servicos</td>
          </tr>
          $endereco_row
        </table>
        <p style="margin:0;font-size:13px;color:#9c8088;line-height:1.5">$mudar</p>
      </div>
    </div>
    <p style="text-align:center;color:#b9a3a9;font-size:11px;margin:14px 0 0">Você recebeu este lembrete porque agendou um horário no $salao.</p>
  </div>
</body>
</html>""")


def build_message(appt, to_email, start_ms, salon, tipo="hora", salon_id=""):
    dt = datetime.fromtimestamp(start_ms / 1000, tz=TZ)
    hora      = dt.strftime("%H:%M")
    data_fmt  = dt.strftime("%d/%m/%Y")
    dia_sem   = DIAS_SEMANA[dt.weekday()]

    # Nome e endereço vêm do cadastro do SALÃO, nunca do agendamento (que é público)
    primeiro  = (texto_limpo(appt.get("cliente")).split() or ["Cliente"])[0][:30]
    salao     = texto_limpo(salon.get("nome")) or SALON_NAME_FALLBACK
    endereco  = texto_limpo(salon.get("endereco"), 160)
    servicos  = " + ".join(texto_limpo(s.get("nome")) for s in (appt.get("servicos") or [])[:10] if s.get("nome")) \
                or "Seu atendimento"
    e = html_lib.escape

    if tipo == "vespera":
        quando = "amanhã" if dt.date() > datetime.now(TZ).date() else "hoje"
        frase, assunto = f"Passando para lembrar do seu horário {quando}.", f"Lembrete: {quando} às {hora} — {salao}"
    else:
        frase, assunto = "Passando para lembrar do seu horário, que é daqui a pouco.", f"Lembrete: seu horário às {hora} — {salao}"
    # Quem agendou com conta consegue remarcar sozinho
    link = f"{SITE_URL}?s={salon_id}&meus=1" if appt.get("clienteUid") and salon_id else ""
    mudar_html = (f'Precisa remarcar ou cancelar? <a href="{e(link)}" style="color:#a1506a">Abra seus horários</a>.'
                  if link else "Precisa remarcar ou cancelar? É só responder este e-mail. Até logo!")

    endereco_row_html = ""
    if endereco:
        endereco_row_html = (
            '<tr><td style="padding:9px 0;color:#9c8088;font-size:13px;border-top:1px solid #eedfd8">Endereço</td>'
            f'<td style="padding:9px 0;text-align:right;font-size:14px;border-top:1px solid #eedfd8">{e(endereco)}</td></tr>'
        )

    html = HTML_TPL.substitute(
        salao=e(salao), primeiro_nome=e(primeiro), dia_sem=dia_sem,
        data_fmt=data_fmt, hora=hora, servicos=e(servicos),
        endereco_row=endereco_row_html, frase=frase, mudar=mudar_html,
    )

    texto = (
        f"Olá, {primeiro}!\n\n"
        f"Lembrete do seu horário no {salao}.\n\n"
        f"Quando: {dia_sem}, {data_fmt}\n"
        f"Horário: {hora}\n"
        f"Serviço(s): {servicos}\n"
        + (f"Endereço: {endereco}\n" if endereco else "")
        + ("\nPrecisa remarcar ou cancelar? " + (link or "É só responder este e-mail.") + "\nAté logo!")
    )

    msg = EmailMessage()
    msg["Subject"] = assunto
    # Remetente: mostra o nome DO SALÃO de cada agendamento (multi-cliente).
    msg["From"] = formataddr((salao or FROM_NAME or "Agendamentos", SMTP_FROM))
    msg["To"] = to_email
    if salon.get("email"):
        msg["Reply-To"] = salon["email"]   # "responder" chega no salão, não em você
    msg.set_content(texto)
    msg.add_alternative(html, subtype="html")
    return msg


def push_send(token, start_ms, salon, salon_id, tipo="hora"):
    """Notificação no aparelho do cliente (Firebase Cloud Messaging, gratuito)."""
    dt = datetime.fromtimestamp(start_ms / 1000, tz=TZ)
    hora = dt.strftime("%H:%M")
    if tipo == "vespera":
        titulo = f"{'Amanhã' if dt.date() > datetime.now(TZ).date() else 'Hoje'} às {hora}"
    else:
        titulo = f"Seu horário é às {hora}"
    nome = texto_limpo(salon.get("nome")) or SALON_NAME_FALLBACK
    messaging.send(messaging.Message(
        token=token,
        data={"titulo": titulo, "corpo": f"Lembrete de {nome}", "salao": salon_id},
        webpush=messaging.WebpushConfig(headers={"Urgency": "high", "TTL": "3600"}),
    ))


def smtp_send(msg):
    if SMTP_PORT == 465:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=30) as s:
            s.login(SMTP_USER, SMTP_PASS)
            s.send_message(msg)
    else:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as s:
            s.ehlo()
            s.starttls()
            s.login(SMTP_USER, SMTP_PASS)
            s.send_message(msg)


# ===================== PROCESSAMENTO =====================
def dados_salao(db, salon_id):
    """Nome/endereço do cadastro e e-mail de login do dono (para o 'responder')."""
    snap = db.collection("saloes").document(salon_id).collection("config").document("main").get()
    cfg = ((snap.to_dict() or {}) if snap.exists else {}).get("config") or {}
    try:
        email = auth.get_user(salon_id).email
    except Exception:
        email = None
    return {"nome": cfg.get("nomeSalao"), "endereco": cfg.get("endereco"), "email": email,
            "vespera": cfg.get("lembreteVespera") is not False}


def process_salon(db, salon_id, now_ms):
    """Devolve (enviados, erros). Os logs são PÚBLICOS: nunca imprimir nome ou e-mail."""
    agora = datetime.fromtimestamp(now_ms / 1000, tz=TZ)
    ate = agora + timedelta(hours=24)
    dias = sorted({agora.strftime("%Y-%m-%d"), ate.strftime("%Y-%m-%d")})
    col = db.collection("saloes").document(salon_id).collection("agendamentos")
    # Só os dias da janela: antes lia o histórico em aberto inteiro a cada rodada
    docs = col.where(filter=FieldFilter("data", "in", dias)).stream()

    enviados = erros = 0
    salon = None
    for doc in docs:
        try:
            a = doc.to_dict() or {}
            if a.get("status") != "agendado" or a.get("reminded") is True:
                continue
            email = str(a.get("email") or "").strip()
            tem_email = bool(EMAIL_RE.match(email))
            token = str(a.get("pushToken") or "")
            if not tem_email and not token:
                continue
            start_ms = appt_start_ms(a)
            if start_ms is None:
                continue
            restante_min = (start_ms - now_ms) / 60000.0
            if 0 < restante_min <= LEAD_MINUTES:
                tipo, campo = "hora", "reminded"
            elif (180 < restante_min <= 24 * 60 and 8 <= agora.hour < 21
                  and a.get("remindedVespera") is not True
                  and start_ms - float(a.get("criadoEm") or 0) >= 24 * 3600 * 1000):
                tipo, campo = "vespera", "remindedVespera"   # quem marcou em cima da hora não recebe este
            else:
                continue

            if salon is None:
                salon = dados_salao(db, salon_id)
            if tipo == "vespera" and not salon["vespera"]:
                continue
            if DRY_RUN:
                print(f"[DRY-RUN] enviaria 1 lembrete — faltam {restante_min:.0f} min — salão {salon_id[:6]}")
            else:
                # Outra rodada pode ter acabado de enviar: confere de novo antes de mandar
                if (doc.reference.get().to_dict() or {}).get(campo) is True:
                    continue
                entregue = False
                if token:
                    try:
                        push_send(token, start_ms, salon, salon_id, tipo)
                        entregue = True
                    except Exception as ex:      # app desinstalado etc.: o e-mail continua
                        print(f"[AVISO] notificação não entregue — {type(ex).__name__}")
                if tem_email:
                    try:
                        smtp_send(build_message(a, email, start_ms, salon, tipo, salon_id))
                        entregue = True
                    except Exception as ex:
                        erros += 1
                        print(f"[ERRO] e-mail, salão {salon_id[:6]} -> {type(ex).__name__}")
                if not entregue:
                    continue
                doc.reference.update({campo: True, "remindedAt": now_ms})
                print(f"[OK] lembrete enviado — salão {salon_id[:6]}")
            enviados += 1
        except Exception as ex:
            # Não marca reminded: na próxima rodada tenta de novo. Só o TIPO do erro vai pro log.
            erros += 1
            print(f"[ERRO] salão {salon_id[:6]} -> {type(ex).__name__}")
    return enviados, erros


def salon_ativo(db, salon_id):
    """Bloqueado ou vencido há mais de 3 dias é ignorado. Sem doc = ativo."""
    try:
        snap = db.collection("assinaturas").document(salon_id).get()
        d = (snap.to_dict() or {}) if snap.exists else {}
        validade = d.get("validadeMs") or 0
        vencido = validade and datetime.now(timezone.utc).timestamp() * 1000 > validade + 3 * 86400000
        return d.get("ativo", True) is not False and not vencido
    except Exception:
        return True


def main():
    if not DRY_RUN and not all([SMTP_HOST, SMTP_USER, SMTP_PASS]):
        sys.exit("ERRO: configure SMTP_HOST, SMTP_USER e SMTP_PASS (ou use DRY_RUN=1 para testar).")

    db = init_firestore()
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    agora_local = datetime.now(TZ).strftime("%d/%m %H:%M")

    alvos = salon_ids(db)
    print(f"== Lembretes | {agora_local} ({TZ.key}) | janela={LEAD_MINUTES}min | "
          f"salões={len(alvos)} | dry_run={DRY_RUN} ==")

    total = falhas = 0
    for sid in alvos:
        try:
            if not salon_ativo(db, sid):
                print(f"[SUSPENSO] salão {sid[:6]} ignorado (assinatura inativa).")
                continue
            ok, erros = process_salon(db, sid, now_ms)
            total += ok
            falhas += erros
        except Exception as ex:      # um salão com problema não derruba os outros
            falhas += 1
            print(f"[ERRO] salão {sid[:6]} -> {type(ex).__name__}")
    print(f"== Fim. {total} lembrete(s) processado(s), {falhas} falha(s). ==")
    if falhas:
        sys.exit(1)                  # deixa a rodada vermelha e o GitHub avisa por e-mail


if __name__ == "__main__":
    main()
