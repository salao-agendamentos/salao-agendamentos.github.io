#!/usr/bin/env python3
"""Abre uma cópia de segurança.

  python restaurar_backup.py arquivo.backup            -> gera arquivo.json para conferência
  python restaurar_backup.py arquivo.backup --gravar   -> grava de volta no Firebase
                                                         (precisa de FIREBASE_SERVICE_ACCOUNT)
A senha é pedida na tela. Gravar substitui os documentos que têm o mesmo caminho e não apaga os demais.
"""
import getpass
import json
import sys

import rotinas

if len(sys.argv) < 2:
    sys.exit(__doc__)
dados = json.loads(rotinas.decifrar(open(sys.argv[1], "rb").read(), getpass.getpass("Senha do backup: ")))
print(f"{len(dados)} registros na cópia.")
if "--gravar" in sys.argv:
    if input('Digite GRAVAR para restaurar no Firebase: ') != "GRAVAR":
        sys.exit("Nada foi alterado.")
    db = rotinas.sr.init_firestore()
    for caminho, doc in dados.items():
        db.document(caminho).set(doc)
        p = caminho.split("/")
        if len(p) == 4 and p[2] == "agendamentos":   # refaz o horário ocupado
            db.document(f"saloes/{p[1]}/ocupados/{p[3]}").set({k: doc.get(k) for k in ("barbeiroId", "data", "inicio", "dur", "status")})
    print("Restaurado.")
else:
    destino = sys.argv[1] + ".json"
    json.dump(dados, open(destino, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("Conferência salva em", destino, "- contém dados pessoais, apague depois de usar.")
