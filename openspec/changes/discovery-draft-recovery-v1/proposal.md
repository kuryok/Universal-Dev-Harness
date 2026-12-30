# Diagnóstico e recuperação do rascunho de descoberta

**Status:** implementada e verificada em 30/12/2026 após aprovação humana. Integrada em main por fast-forward até `2f2a2d0` após aprovação humana em 30/12/2026. [Evidências](verification-summary.json). Base `7878e13`, branch `feat/discovery-draft-recovery-v1-verified`. [Delta](t1-draft-recovery.md) · [Tarefas](tasks.md).

O E2E relatou HTTP 200, 600 eventos, 206.107 bytes, custo zero e término normal. O job falhou com DISCOVERY_FLOW_ERROR. A etapa exata permanece desconhecida. O código prevê 4096 tokens para OpenRouter antes dos limites efetivos. A comparação entre 2082 tokens de conclusão e 2048 relatados exige registrar o valor enviado e a composição do uso.

Autorizar uma segunda chamada manual apenas após rejeição documentada da primeira saída. Preservar respostas, revisão otimista, aprovação humana e limites de custo. O Core decide e a UI apresenta a decisão. A sessão histórica do E2E recebeu autorização humana específica para uma tentativa manual. O operador local deve conferir a revisão, a falha anterior, a ausência de jobs ativos e o orçamento antes de registrar a autorização pelo Core.

Separar o teto de transporte do limite de conteúdo na descoberta OpenRouter gratuita. A edição local de 512 KiB fica reservada ao ensaio anterior. Implementar em worktree limpa a partir da base, preservando a edição original.

Fora do escopo ficam migração, dependências, alterações em arquivos protegidos, testes de aceite, execução de planos e chamadas reais sem autorização própria. O risco de cobrança adicional exige ação humana explícita e aplicação integral dos limites do provedor e do Core.
