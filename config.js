/* Ajustes gerais do Agenda Salão. Este arquivo é PÚBLICO: nunca coloque senha ou token aqui. */
window.AGENDA = {
  // a mensalidade não fica aqui: ela é definida no painel (admin.html)
  diasTeste: 14,         // dias de teste grátis (se mudar, mude também em firestore.rules)
  responsavel: "Eduardo Henrique de Matos",       // seu nome completo ou razão social (termos e privacidade)
  documento: "",         // CPF ou CNPJ (opcional)
  email: "eduardohmatos0511@gmail.com",             // e-mail de contato
  whatsapp: "554799165739",          // só números, com DDI e DDD. Ex.: 5541999998888
  enderecoNovo: "",      // depois de mudar de hospedagem: "https://SEU-SITE.pages.dev/" (o endereço antigo redireciona sozinho)
  vapidKey: "",          // Firebase > Configurações do projeto > Cloud Messaging > Certificados push da Web
  recaptchaKey: ""       // chave de site do reCAPTCHA Enterprise (proteção App Check)
};
