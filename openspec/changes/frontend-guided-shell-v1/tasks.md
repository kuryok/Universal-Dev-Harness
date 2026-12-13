# Tarefas — Change 11

[Proposta](proposal.md) · [Delta T1](t1-guided-read-only-shell.md)

- [x] Criar worktree e branch `feat/frontend-guided-shell-v1` a partir de `main` limpa em `d7832f9`.
- [x] Preparar a proposta, o delta verificável e a lista fechada de arquivos.
- [x] Portão 1 e reaproveitamento/versionamento do template aprovados pelo usuário em 12/12/2026 sobre c8f61b3. A autorização abrange apenas T1 na worktree dedicada.
- [x] T1.1 — Importar apenas os arquivos permitidos, travar dependências, adaptar tema e documentar orientação local. Verificar com lint, checagem de formato, tipos, testes de tema e build.
- [x] T1.2 — Implementar a tela guiada e o cliente das três leituras, com testes complementares de contrato, sessão e estados da tela.
- [ ] T1.3 — Servir o build real pelo Core no Debian 13. Ensaio de navegador concluído contra o Core real. Candidato `cf8ef4e` e revisão independente de código sem achados. Recheck Debian nativo em 13/12: frontend 22/22 e build, estrutura 21/21, OpenAPI 4/4, scripts/dev conformance READY e POCs 4/4; duas fulls 548/549 (0 skips), bloqueadas por E2E e espera de recibo. As quatro imagens fixadas estão presentes. Selados não iniciados; R2 formal e Portão 2 pendentes conforme [resumo de verificação](verification-summary.json).
- [x] Emenda de correção do bloqueio de provisionamento autorizada pelo usuário em 13/12/2026; decisão e arquivos em [emenda T1](t1-provision-startup-fix.md).
- [ ] T1.4 — Acrescentar regressões, iniciar as duas sondas consumidoras independentemente, preservar recusas/limpeza/limites e verificar novamente o candidato consolidado.
- [ ] Registrar o resumo compacto das evidências, atualizar documentos ativos afetados e obter aprovação humana do Portão 2 antes de integrar.
