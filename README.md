# Agenda Salão

Agendamento online multi-salão. Cada estabelecimento tem conta, dados isolados e link próprio (`/?s=ID`).

| Arquivo | Para que serve |
|---|---|
| `index.html` | O sistema inteiro (página do cliente + painel do dono) |
| `manifest.webmanifest`, `sw.js`, `icon-*.png` | Instalação como app e notificações |
| `config.js` | Seus dados de contato, preço e chaves públicas |
| `conheca.html` | Página de vendas |
| `termos.html`, `privacidade.html`, `paginas.css` | Textos legais |
| `admin.html` | Painel para administrar os salões (só para quem está em `admins`) |
| `send_reminders.py`, `requirements.txt` | Lembretes na véspera e 1 hora antes |
| `rotinas.py` | Teste de 14 dias, Pix, resumo do painel e cópia de segurança |
| `restaurar_backup.py` | Abre ou restaura uma cópia de segurança |
| `.github/workflows/reminders.yml` | Liga o robô a cada 15 minutos |
| `firestore.rules` | Cópia das regras do banco. Quem vale é o Console do Firebase |

Segredos (Settings → Secrets and variables → Actions): `FIREBASE_SERVICE_ACCOUNT`, `SMTP_HOST`, `SMTP_PORT`,
`SMTP_USER`, `SMTP_PASS`, `SMTP_FROM`, `FROM_NAME`. `SALON_ID` fica vazio para atender todos os salões.

Opcionais, cada um liga um recurso: `BACKUP_SENHA` (cópia de segurança diária por e-mail), `MP_ACCESS_TOKEN` (Pix automático),
`HEALTHCHECK_URL` (aviso de robô parado). Variável `SITE_URL`: endereço do site, terminado em `/`.

Este repositório é público: nunca coloque senhas, chaves ou dados de clientes nos arquivos ou nos logs.
