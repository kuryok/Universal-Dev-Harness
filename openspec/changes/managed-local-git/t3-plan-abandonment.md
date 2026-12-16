# T3 — Abandono explícito de plano não promovido e leitura estruturada de estado/diff local

**Estado:** Aprovada pelo usuário em 16/12/2026 (`c2e5560`), implementada no candidato isolado `b7f17b0` na branch `feat/managed-local-git-t3`, verificada com gates completos + R2/F-02 `PASS` (`0/0/0`) e **aguardando autorização humana explícita para integrar em `main`**. Depende de T1 (`4f38deb`) e T2 (`f66d0f0`) integradas em `main` (`725e823`). Próximo incremento planejado: T4 (exposição HTTP/OpenAPI).

## Decisões fechadas

- **Superfície somente interna em Python:** `PlanOrchestrator.abandon_plan(ref, *, approval_revision: int, plan_sha256: str) -> PlanAbandonResult` e `PlanOrchestrator.plan_git_status(ref, *, approval_revision: int, plan_sha256: str) -> PlanGitStatus`, com o suporte correspondente em `PlanBranch`/funções de leitura em `udh/execution/handoff.py`. Não haverá rota HTTP, comando CLI, contrato OpenAPI, migração SQLite, dependência nova nem mudança em `frontend/`. A exposição fica para a T4.
- **Registro do abandono no Git externo do Core (escolha do usuário em 16/12/2026):** uma ref privada e imutável `refs/udh/abandoned/<plan_id>/<runs_id>/<base>/<origin>` aponta para a ponta preservada do plano, seguindo o padrão de `refs/udh/promoted/` da T2. O SQLite permanece em `v13` e nada é gravado nele. Estados de run, tentativas, aceites e entregas persistidos ficam intactos. O SQLite não guarda o estado `ABANDONED`. A decisão aparece apenas nessa ref, gravada exclusivamente pelo Core sob `lock_plan_git`.
- **Árvore limpa obrigatória (escolha do usuário):** o abandono exige worktree limpo e idêntico, arquivo por arquivo, à ponta da branch do plano. Se o worktree estiver sujo, a operação recusa sem mutação e não captura o conteúdo. Todo o conteúdo descartado da cópia de trabalho continua no commit preservado pela ref de abandono. Nenhum commit é apagado.
- **Somente o plano vigente (escolha do usuário):** os dois métodos usam `plan_execution_snapshot`, que exige a revisão aprovada vigente e o digest ativo. O destravamento de workspace com branch ativa de revisão substituída fica fora da T3 (ver Riscos).
- `managed_local_git` continua `False` por padrão. Ambos os métodos exigem `managed_local_git=True`, caso contrário lançam `PlanOrchestrationError`. Nenhum fluxo existente (`run_next`, `promote_plan`, `deliver=True`) abandona um plano automaticamente.

## Comportamento adicionado

### A. Abandono explícito (`abandon_plan`)

1. **Serialização e pré-condições de domínio:** `_ensure_external_git_dir` e `lock_plan_git(git_dir, workspace)` envolvem leitura, validação, transição e revalidação. Ler `plan_execution_snapshot(...)`, validar todos os contratos B4.2 selados (`verify_contract_seal`) e recusar se houver pendência `UNKNOWN` ativa em qualquer ticket ou na integração (efeito externo não reconciliado). São aceitos os estados de ciclo de vida `PENDING`, `IN_PROGRESS` interrompido, `BLOCKED`, `DONE`, `READY_FOR_DELIVERY` e `DELIVERED` não promovido.
2. **Vínculo Git coerente, sem reparo:** exigir `PlanBranch` ativo vinculado a `(plan_id, runs_id)`, com a mesma verificação de coerência da retomada T1 (`_verify_managed_ticket_chain(..., allow_interrupted=True)`). Também exigir `HEAD` simbólico direto em `refs/heads/udh/plan/<plan_id>`, `origin` ainda em `base`, marcador único em `base` e `git merge-base --is-ancestor <base> <tip>`. A `verify_worktree_clean` deve retornar `head_commit_sha == tip`. Não pode existir ref em `refs/udh/promoted/<plan_id>/` nem em `refs/udh/abandoned/<plan_id>/`. Uma branch divergente, um estado parcial ou outro plano ativo provocam recusa. O abandono não serve para consertar a pasta.
3. **Transição em 4 etapas, segura contra interrupção:**
   - Etapa 1 (`git update-ref --no-deref --stdin`): `verify <origin> <base>`, `verify <marker> <base>`, `verify <ref> <tip>` e `create refs/udh/abandoned/<plan_id>/<runs_id>/<base>/<origin> <tip>`. A partir daqui, a decisão está registrada e a ponta fica preservada.
   - Etapa 2: conferir `HEAD == <ref>`, `<origin> == <base>` e `<ref> == <tip>`, e então executar `git symbolic-ref HEAD <origin>`.
   - Etapa 3: restaurar a cópia de trabalho para `base` com `git read-tree --reset -u <base>` e `git clean -fdx` (o mesmo mecanismo de `PlanBranch.restore`). Em seguida, conferir que `verify_worktree_clean` retorna `head_commit_sha == base`.
   - Etapa 4 (`git update-ref --no-deref --stdin`): `verify <origin> <base>`, `verify <abandoned> <tip>`, `delete <marker> <base>` e `delete <ref> <tip>`.
   - Revalidação final: `HEAD == <origin> == base`, `<abandoned> == tip`, `refs/udh/plan/` vazio, `refs/heads/udh/plan/` vazio e árvore limpa 1:1 com `base`. Uma interrupção entre etapas deixa um estado parcial que `PlanBranch`, `require_unmanaged_head`, `promote_plan`, `abandon_plan` e `plan_git_status` recusam com falha fechada, sem reparo silencioso.
4. **Idempotência e bloqueio de reabertura:**
   - Retornar `PlanAbandonResult` imutável com `to_dict()`, `status` igual a `'ABANDONED'` ou `'ALREADY_ABANDONED'`, `reason_code` igual a `'PLAN_BRANCH_ABANDONED'` ou `'PLAN_BRANCH_ALREADY_ABANDONED'`, `already_abandoned`, `origin_ref`, `plan_ref`, `abandoned_ref`, `base_commit_sha`, `abandoned_commit_sha`, os campos de identidade do plano, `ticket_states` (id → estado) e `integration_state` (ou `None`).
   - Repetir `abandon_plan` quando o vínculo ativo do plano não existe mais e há exatamente uma ref válida em `refs/udh/abandoned/<plan_id>/`, compatível com `runs_id`, com `origin` direta fora do prefixo reservado e `base` ancestral de `tip`, retorna `ALREADY_ABANDONED` sem nenhuma escrita. A repetição continua válida depois que outro plano iniciou ou que a origem avançou, porque o registro é imutável. Registros duplicados, simbólicos ou incompatíveis provocam `HandoffError`.
   - `PlanBranch.validate` passa a recusar com `HandoffError`, sem criar branch, qualquer `run_next` ou `promote_plan` de um `plan_id` presente em `refs/udh/abandoned/<plan_id>/`. `abandon_plan` de um plano já promovido recebe a mesma recusa. Tentar de novo exige uma nova revisão aprovada ou um novo `change_id`, que gera um novo `plan_id`.
   - Depois do abandono, o mesmo workspace aceita abrir um novo plano aprovado com `managed_local_git=True` a partir de `origin` em `base`, preservando `refs/udh/abandoned/` e `refs/udh/promoted/` anteriores. Também volta a aceitar a execução normal com `managed_local_git=False`.
5. **Plano não iniciado:** sem vínculo ativo e sem registro, o plano vigente é recusado com `ConflictError` (`nada a abandonar`). Nenhuma ref é criada.

### B. Leitura determinística de estado/diff (`plan_git_status`)

1. **Somente leitura e consistente:** sob `lock_plan_git`, com o snapshot vigente do SQLite, sem escrever arquivos, índice, refs, configuração Git ou SQLite. Usar apenas comandos Git de leitura (`for-each-ref`, `symbolic-ref`, `show-ref`, `rev-list`, `diff-tree`/`diff` árvore-a-árvore com `-z --no-renames`, `status --porcelain --ignored` com `--no-optional-locks`). Se outra execução tiver o bloqueio, a leitura recusa com `HandoffError`, sem esperar.
2. **Estados mutuamente exclusivos** em `PlanGitStatus.state`:
   - `NOT_STARTED`: sem vínculo nem registro do plano. `HEAD` está numa branch local fora do prefixo reservado e não há outro plano ativo.
   - `ACTIVE`: vínculo íntegro do próprio plano.
   - `PROMOTED`: registro válido único em `refs/udh/promoted/<plan_id>/`.
   - `ABANDONED`: registro válido único em `refs/udh/abandoned/<plan_id>/`.
   - `OTHER_PLAN_ACTIVE`: há vínculo de outro plano. Os identificadores e o conteúdo desse outro plano não são expostos.
   - Estado parcial, ambíguo (por exemplo, registros promovido e abandonado ao mesmo tempo), simbólico ou divergente lança `HandoffError` sem mutação.
3. **Campos:** identidade do plano, `plan_id`, `runs_id`, `origin_ref`, `plan_ref`, `record_ref` (ref promovida/abandonada ou `None`), `base_commit_sha`, `tip_commit_sha` (ponta ativa, promovida ou abandonada), `head_ref` e `head_commit_sha`. Quando o estado é `ACTIVE`, `worktree_clean` é `true` ou `false`; nos demais estados, `None`. `commits` lista os SHAs de `base..tip` em ordem topológica reversa determinística, sem mensagens nem autores, com limite de 200 e `commits_truncated`. `changed_files` traz entradas `{path, status ∈ {A, M, D, T}, additions, deletions}` de `base..tip`, ordenadas por caminho, com `additions`/`deletions` `None` para binários, limite de 500 e `files_truncated`. Inclui ainda totais `files_changed`, `total_additions` e `total_deletions`. Não há conteúdo de patch nem diferenças não commitadas. Os caminhos chegam por `-z` e são decodificados de forma estrita em UTF-8. Um caminho inválido lança `HandoffError`. Para `NOT_STARTED` e `OTHER_PLAN_ACTIVE`, `commits` e `changed_files` ficam vazios.
4. `PlanGitStatus` é imutável e tem `to_dict()` serializável em JSON canônico. Duas leituras consecutivas sem mudança devolvem resultados idênticos.

### C. Política de erros

Pré-condições de ciclo de vida não atendidas (plano não iniciado, pendência `UNKNOWN`, revisão substituída ou digest não vigente) lançam `ConflictError`. Quando `managed_local_git=False`, lançam `PlanOrchestrationError`. Recusas de integridade Git, `TrustStore`, concorrência ou estado parcial lançam `HandoffError`. Todos são subclasses de `CoreError`. Em toda recusa, arquivos, índice, refs Git e SQLite permanecem inalterados, exceto o estado parcial deixado por uma interrupção já registrada na etapa 1, que continua bloqueado.

## Critérios observáveis

- **Abandono de plano com falha:** P1 tem um ticket `BLOCKED` após uma tentativa rejeitada e outro aceito numa branch com commits. `abandon_plan` devolve `status='ABANDONED'`, `HEAD == origin == base`, árvore limpa 1:1 com `base`, a ref `refs/udh/abandoned/...` em `tip` com `tip` ancestral e alcançável e as refs de marcador e de branch de trabalho removidas. O conteúdo lógico do SQLite fica inalterado (`iterdump` idêntico), com os mesmos estados de run e tentativas → testes: `tests/test_plan_orchestrator.py`, `tests/test_managed_local_git.py`.
- **Abandono de plano `DELIVERED` não promovido e no-op:** abandonar P1 em `DELIVERED` preserva `tip` na ref de abandono e mantém `origin` em `base`. Depois disso, `promote_plan(P1)` é recusado. Abandonar um plano ativo sem commits (`tip == base`) também funciona → testes: `tests/test_plan_orchestrator.py`, `tests/test_managed_local_git.py`.
- **Idempotência e bloqueio de reabertura:** repetir `abandon_plan(P1)` devolve `ALREADY_ABANDONED` sem mutação Git, inclusive depois que P2 iniciou ou foi promovido. `run_next(P1, managed_local_git=True)` e `promote_plan(P1)` são recusados sem criar branch. `abandon_plan` de um plano promovido também é recusado → testes: `tests/test_plan_orchestrator.py`, `tests/test_managed_local_git.py`.
- **Próximo plano após abandono:** P2 (nova `approval_revision` do mesmo `change_id` ou novo `change_id`) parte de `base`, mantém `origin` em falhas e rollbacks, pode ser promovido e preserva os registros de P1. Em seguida, uma execução com `managed_local_git=False` volta a ser aceita → teste: `tests/test_plan_orchestrator.py`.
- **Recusas sem mutação:** worktree sujo, arquivo não rastreado ou ignorado, `HEAD` destacado ou trocado, `origin` movida, marcador ou branch adulterados, ponta divergente dos checkpoints persistidos, pendência `UNKNOWN`, plano não iniciado, `managed_local_git=False`, revisão substituída, outro plano ativo e disputa concorrente entre processos (`lock_plan_git`). Comparar arquivos, índice, refs e SQLite antes e depois → testes: `tests/test_managed_local_git.py`, `tests/test_plan_orchestrator.py`.
- **Interrupção injetada:** interromper após as etapas 1, 2 e 3 deixa estado parcial que `run_next`, `promote_plan`, `abandon_plan`, `plan_git_status` e a execução não gerenciada recusam, sem reparo, sempre com a ref de abandono preservando `tip` → teste: `tests/test_managed_local_git.py`.
- **Leitura de estado/diff:** `plan_git_status` devolve `NOT_STARTED`, `ACTIVE` (com `worktree_clean` `true` e `false`), `PROMOTED`, `ABANDONED` e `OTHER_PLAN_ACTIVE` nos cenários correspondentes. Lista os SHAs de `base..tip` e os arquivos `A/M/D` com contagens, inclusive binário (`None`) e caminho com espaço ou acento. Aplica os limites de 200 commits e 500 arquivos com `*_truncated`. É idêntico em duas leituras e não muta arquivos, índice (bytes e `mtime`), refs ou SQLite. Lança `HandoffError` em estado parcial ou ambíguo → testes: `tests/test_managed_local_git.py`, `tests/test_plan_orchestrator.py`.
- **Regressão:** a suíte complementar completa passa com `managed_local_git=False`, mais as seleções T1 e T2 existentes, sem rede nem credenciais GitHub → suíte complementar completa.

## Arquivos permitidos para o candidato T3

- `udh/execution/handoff.py`
- `udh/planning/plan_orchestrator.py`
- `tests/test_managed_local_git.py`
- `tests/test_plan_orchestrator.py`

Documentação separada do candidato: `proposal.md`, este delta, `tasks.md`, `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md` e, no fechamento, `verification-summary.json`.

## Fora de escopo

Destravar ou abandonar branch ativa de revisão substituída ou de plano órfão; capturar conteúdo sujo no abandono; remover, compactar ou fazer GC de `refs/udh/abandoned/` ou `refs/udh/promoted/`; reativar plano abandonado; troca automática entre planos; merge commit, squash, rebase ou force-push; conteúdo de patch ou diff de arquivos não commitados; política de `.gitignore`/snapshot de arquivos ignorados; estado `ABANDONED` ou alteração no SQLite (`v14+`); HTTP, CLI ou OpenAPI (T4); `frontend/`; GitHub/rede.

## Riscos e dependências novas

- Zero dependências novas. `pyproject.toml` permanece somente com stdlib.
- **Decisão fora do SQLite:** o abandono só aparece na ref Git privada. Uma leitura do SQLite continua mostrando o plano vigente com seus estados anteriores. Para mitigar, `run_next` e `promote_plan` consultam o registro dentro de `PlanBranch.validate`, e a T4 deverá expor o estado por `plan_git_status`. Formalizar o estado no SQLite exigirá um change próprio.
- **Revisão substituída com branch ativa:** o workspace continua travado, porque `plan_execution_snapshot` só lê o plano vigente. Isso já acontece hoje e não é agravado pela T3. Fica registrado para um incremento futuro.
- **Interrupção entre etapas:** deixa estado parcial com falha fechada, sem retomada automática, como na T2. A ref de abandono criada na etapa 1 garante que nenhum commit se perde. A recuperação manual fica para um incremento futuro.
- **`git clean -fdx` na etapa 3:** só é executado depois de comprovar árvore limpa 1:1 com `tip`, já preservada. Portanto, não remove conteúdo exclusivo. O aviso do README sobre workspace dedicado e descartável continua valendo.
- **Leitura sob bloqueio exclusivo:** `plan_git_status` falha enquanto `run_next` estiver rodando. A T4 deverá tratar isso como estado ocupado.
