# Checklist T6 (`C10-06`) — Fechamento OpenAPI `1.0.0`, Regressão Completa e Integração do Change 10

- **Identificador:** `C10-06` (fechamento backend do Change 10; consolidação de `FE-11`–`FE-21`).
- **Estado:** **MERGED_TO_MAIN**. Portão 1 aprovado em 11/12/2026; candidato `bbee896`, gates e R2/F-02 PASS. Portão 2 aprovado em 12/12/2026 sobre `e110cda`; fast-forward comprovado até `e654da2` e comprovação documental posterior em main.
- **Branch dedicada:** `feat/change10-http-api-full-backend-exposure`
- **Base `main` verificada:** `07f08e9ccdc51f6f898c87907e6370753cb44711` (`07f08e9`, encerramento do Change 9)
- **Commit inicial de governança T0 na branch:** `5ebf960a071aa6d5ca5161abfdbc09265379adf5` (`5ebf960`, `docs: atualizar governanca e retomada pos-Change 9` — primeiro commit acima de `main` na linhagem da branch, contendo a atualização de `AGENTS.md`, `MEMORY.md` e `openspec/project.md` da etapa T0)
- **Base pós-T5 na redação de T6:** `551af89eda5071cf6bce6bc44499cbae52f9c014` (`551af89`, pós-fechamento da T5 `5480f65` / `516d54f`)
- **Referências:** [proposal.md](proposal.md) · [tasks.md](tasks.md) · [delta T2](t2-discovery-and-spec-validation.md) · [delta T3](t3-plans-orchestration-and-review.md) · [delta T4](t4-protected-apps-and-deliveries.md) · [delta T5](t5-dependencies-and-provision-api.md) · [verification-summary.json](verification-summary.json) · [contrato OpenAPI](../../../contracts/udh-api.openapi.json).

---

## 1. Objetivo, Decisões de Congelamento e Limites

1. **Zero edições de código do Core/runtime na T6:** todo o recorte funcional `FE-11`–`FE-21` foi implementado e verificado em T1 (`f6cb1b7`), T2 (`21d3a92`), T3 (`8cfd4b5`), T4 (`db7d761`) e T5 (`5480f65`). A T6 **não altera** `udh/**`, `bin/**`, `scripts/**`, `pyproject.toml`, `runtime/**` nem `bootstrap/slice1/**`. Caso qualquer gate revele regressão real em código ou runtime, a execução deve **parar imediatamente**; nenhuma edição fora da lista fechada é permitida sem emenda documentada e nova aprovação humana prévia.
2. **Congelamento semântico do OpenAPI 3.1 em `"1.0.0"`:**
   - Em `contracts/udh-api.openapi.json`, alterar **exclusivamente**:
     - `info.version`: `"0.10.0-t5"` → `"1.0.0"`;
     - `info.description`: `"Contrato HTTP loopback (127.0.0.1) do Core determinístico UDH (Change 10 T5). Todas as rotas /api/* exigem cabeçalho X-UDH-Token, Host 127.0.0.1:<port> e validação de origem B1.7."` → `"Contrato HTTP loopback (127.0.0.1) do Core determinístico UDH (Change 10). Todas as rotas /api/* exigem cabeçalho X-UDH-Token, Host 127.0.0.1:<port> e validação de origem B1.7."`.
   - Preservar integralmente todas as **85 rotas (`paths`)**, **92 operações HTTP**, esquemas fechados, respostas e `ApiTokenAuth` (`X-UDH-Token`), em paridade exata com `API_ROUTE_SPECS` de `udh/web/server.py`. Zero novas rotas, campos ou mudanças comportamentais.
   - Em `tests/test_openapi_contract.py`, alterar **exclusivamente** a asserção de versão em `test_openapi_document_validity_and_route_parity` (`'0.10.0-t5'` → `'1.0.0'`), sem remover nem enfraquecer nenhuma das 4 verificações existentes da suíte.
3. **Separação em dois portões humanos explícitos:**
   - **Portão Humano 1 (aprovação deste checklist):** autoriza apenas gerar o commit candidato isolado de T6 (`1.0.0`), executar todos os gates em Debian 13 nativo, concluir a revisão independente final R2/F-02 (`PASS`), gravar `verification-summary.json` (`<= 32 KiB`, `merge_readiness: "READY_FOR_HUMAN_APPROVAL"`, `human_approval.integration_in_main: false`) e sincronizar os documentos ativos na branch `feat/change10-http-api-full-backend-exposure`. **Não** autoriza merge em `main`.
   - **Portão Humano 2 (aprovação posterior de integração):** somente após apresentação das evidências verificadas e R2/F-02 `PASS`, uma aprovação humana explícita separada autoriza a sequência do Gate 10: registrar apenas a aprovação (`merge_readiness: "APPROVED_FOR_FAST_FORWARD"`, `human_approval.integration_in_main: true`), conferir o SHA autorizado e executar `git merge --ff-only`. **Somente após confirmar o fast-forward bem-sucedido** registrar `MERGED_TO_MAIN`, reconciliar os avisos de integração e atualizar a seção `Marco atual` em `AGENTS.md`, em commit documental posterior sobre `main`. Aprovação recebida não significa integração concluída. Tag anotada e `git push` só ocorrem se explicitamente autorizados.
4. **Preservação explícita de arquivos congelados, protegidos, linhagem T0 e emenda OCI T4:**
   - **Linhagem `main..HEAD` e commit T0 `5ebf960`:** o intervalo `07f08e9..5ebf960` corresponde ao commit prévio de governança da etapa T0 (`AGENTS.md`, `MEMORY.md`, `openspec/project.md`), que já reside na branch e integrará `main` no `git merge --ff-only`; o recorte do Change 10 propriamente dito corresponde a `5ebf960..<candidate_T6>`. A T6 **não** altera `AGENTS.md` nas Fases 1–3 pré-merge (alterando apenas a seção `Marco atual` após o Portão Humano 2 e a confirmação do fast-forward). Na Fase 1, reconciliar factualmente a linha 4 de `openspec/changes/http-api-full-backend-exposure/tasks.md` para apontar `main` em `07f08e9` e esclarecer que `5ebf960` é o commit inicial da branch, preservando o registro histórico de T0 sem reescrita silenciosa.
   - **Diff obrigatório vazio contra `main` (`07f08e9`):** `bootstrap/slice1/**`, `udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `udh/execution/gateway.py`, `pyproject.toml`, `bin/**`, `scripts/**` e os 4 documentos históricos/baseline verificados por SHA-256 em `tests/test_repo_structure.py`.
   - **Emenda OCI T4 preservada sem expansão (`runtime/`):** no diff `main..<candidate_T6>` sob `runtime/`, **somente** os dois manifestos explicitamente aprovados em 11/12/2026 podem divergir:
     - `runtime/opencode-image-manifest.json` (`sha256:4e0b42d9125c38c1fa86cf6f80dc7e2d4f27abc53b4cb85c4e829b9f0994fe2c`);
     - `runtime/provision-image-manifest.json` (`sha256:4a15f828556346720d7ea53400c0722b855fdbbc581779a3871db9c9d08aeac5`).
   - **Fronteiras estruturais permanentes:** `frontend/` permanece **não criado**; `dependencies = []` em `pyproject.toml` (100% Python 3 stdlib); `udh/` contém somente arquivos `.py` regulares, exatamente 4 arquivos de topo (`__init__.py`, `__main__.py`, `app.py`, `operator.py`) e 9 subpacotes; SQLite permanece em `v1–v13` (sem `v14+`); `policy_v2_sha256()` permanece `d06d749702fccfa89015fdb807b15667a46e0770188b1259e210c92db7645478`; nenhum relaxamento em `B1.7`, `B3.6`, `a-<24hex>.localhost` ou `DEF-04`.
5. **Dívidas `MINOR`, incidentes preservados e correções documentais obrigatórias:**
   - As dívidas técnicas `MINOR` não bloqueantes já registradas em T2 (`RecursionError` em payloads persistidos profundos de `DiscoveryFlow` e leitura HTTP fail-closed de sessões legadas da CLI com texto privado) e em T3 (teste dedicado de serialização de dois jobs no mesmo plano e leitura adicional da projeção `200` de handoff) permanecem **fora de escopo da T6** e continuam registradas explicitamente, sem reabrir código de `udh/**`.
   - O incidente operacional da T5 (`AGENT_STREAM_INTERRUPTED` do Pi no teste de doctor na primeira full independente, com causa exata não determinada, seguido por isolado `1/1` e full independente final `549/549` sem alterar fontes/testes/limites) permanece preservado em `verification-summary.json` sem afirmar estabilização comprovada; qualquer nova ocorrência nos gates de T6 deverá ser relatada integralmente.
   - Na fase de fechamento documental (Fase 3), **reconciliar integralmente** os três documentos ativos de `docs/frontend/` para refletir o contrato congelado OpenAPI `1.0.0` (`85` rotas / `92` operações), incluindo:
     - `docs/frontend/BACKEND-CAPABILITY-MAP.md`: corrigir a linha 413 (`CAP-18 — Revisão Independente F-02 e Aceite de Ticket Gerenciado`, sobrescrita por engano com texto de dependências/T5 `5480f65`) e suas linhas 414–415 para refletir as rotas de revisão/aceite da T3 (`routes_planning.py`); atualizar os digests da emenda OCI T4 nas linhas 139 (`4e0b42d9...`) e 141 (`4a15f828...`); e atualizar as marcações desatualizadas de "Zero exposição HTTP" / "Serviço interno apenas" em `CAP-08`, `CAP-09`, `CAP-10`, `CAP-16`, `CAP-18`, `CAP-19`, `CAP-21`, `CAP-22` e `CAP-23`;
     - `docs/frontend/FRONTEND-API-CONTRACT.md`: reconciliar as referências desatualizadas de status/versão nas linhas 225, 227 (`T1–T4` → `T1–T6`), 296 (`0.10.0-t4`) e 306 (`0.10.0-t5`) ao contrato congelado OpenAPI `1.0.0` (`85` rotas / `92` operações);
     - `docs/frontend/FRONTEND-INTEGRATION-MATRIX.md`: reconciliar o resumo quantitativo (linhas 16–23), atualizar `FE-11`–`FE-21` (Change 10) e `FE-22`/`FE-28` (já implementados e integrados em `main` no Change 9, ainda marcados como `NOT_IMPLEMENTED`), mantendo `FE-23`–`FE-27` como `NOVO_BACKEND_NECESSARIO` / fora de escopo e `frontend/` não criado.

---

## 2. Lista Fechada de Arquivos Permitidos por Fase

### Fase 1 — Especificação e revisão documental (antes do Portão Humano 1)
- **Novo:** `openspec/changes/http-api-full-backend-exposure/t6-release-and-verification.md`
- **Modificados:** `openspec/changes/http-api-full-backend-exposure/tasks.md` *(incluindo reconciliação factual da linha 4 para `main` `07f08e9` + commit inicial T0 `5ebf960`)*, `openspec/changes/http-api-full-backend-exposure/proposal.md`, `STATE.md`, `MEMORY.md`, `README.md`, `openspec/project.md`
- **Definição de `<pre_T6_commit>`:** o SHA do commit documental resultante desta Fase 1 (ou de eventual commit documental imediato de registro do Portão Humano 1), sempre igual a `<candidate_T6>^` (pai direto do commit candidato isolado da Fase 2).
- **Contrato vigente preservado nesta fase:** `contracts/udh-api.openapi.json` permanece em `"0.10.0-t5"` e `tests/test_openapi_contract.py` permanece inalterado até aprovação humana.

### Fase 2 — Commit candidato isolado de implementação T6 (somente após Portão Humano 1)
- **Modificados (exclusivamente estes 2 arquivos, tendo `<pre_T6_commit>` como pai direto):**
  1. `contracts/udh-api.openapi.json` *(apenas `info.version: "1.0.0"` e `info.description` para `(Change 10)`)*
  2. `tests/test_openapi_contract.py` *(apenas asserção `doc.get('info', {}).get('version') == '1.0.0'`)*
- Todos os gates de verificação e a revisão independente final R2/F-02 executam **sobre este commit candidato isolado**.

### Fase 3 — Fechamento documental pós-R2 `PASS`, registro da aprovação e comprovação pós-merge
- `openspec/changes/http-api-full-backend-exposure/t6-release-and-verification.md`
- `openspec/changes/http-api-full-backend-exposure/verification-summary.json` *(`<= 32 KiB` / `32768` bytes)*
- `openspec/changes/http-api-full-backend-exposure/proposal.md`
- `openspec/changes/http-api-full-backend-exposure/tasks.md`
- `STATE.md` *(`<= 60` linhas e `<= 450` palavras)*
- `MEMORY.md` *(`<= 35` linhas e `<= 300` palavras)*
- `README.md`
- `openspec/project.md`
- `docs/architecture/REPO-STRUCTURE.md` *(conferir paridade dos 11 módulos de `udh/web/` e referência ao OpenAPI `1.0.0`; editar somente se houver divergência)*
- `docs/frontend/BACKEND-CAPABILITY-MAP.md` *(correção de `CAP-18` linhas 413–415, digests da emenda T4 nas linhas 139/141 e reconciliação de `CAP-08/09/10/16/18/19/21/22/23` ao OpenAPI `1.0.0`)*
- `docs/frontend/FRONTEND-API-CONTRACT.md` *(alinhamento ao OpenAPI `1.0.0`, `85` rotas / `92` operações, incluindo linhas 225, 227, 296 e 306)*
- `docs/frontend/FRONTEND-INTEGRATION-MATRIX.md` *(reconciliação do resumo quantitativo, `FE-11`–`FE-21` e `FE-22`/`FE-28`, mantendo `FE-23`–`FE-27` pendentes)*
- `AGENTS.md` *(exclusivamente após o Portão Humano 2 e confirmação do fast-forward, atualização enxuta apenas da seção `Marco atual` no commit documental posterior em `main`, sem alterar regras invioláveis nem acumular histórico; preservado o diff prévio de T0 `07f08e9..5ebf960` já presente na branch)*

> **Explicitamente fora da lista permitida:** `docs/frontend/RELATORIO.MD` (registro histórico da auditoria `01e9123`), `docs/frontend/FRONTEND-ARCHITECTURE.md`, qualquer arquivo em `udh/**`, `runtime/**`, `bootstrap/**`, `bin/**`, `scripts/**`, `pyproject.toml` ou criação de `frontend/`.

---

## 3. Gates Obrigatórios de Verificação e Critérios Verificáveis (`C10-06`)

Todos os gates executam **100% offline** em **Debian 13 nativo** (Podman rootless, backend `stub` no Gateway, fixture HTTPS local de pacotes, sem credenciais reais), **sem reaproveitar logs de T5** e sempre com `PYTHONDONTWRITEBYTECODE=1`. Se o workspace contiver diretórios injetados pelo ambiente (`.agents`, `.aws`, `.codex`), executar as suítes em **cópia limpa descartável** (preservando os diretórios injetados do workspace sem removê-los).

1. **Auditoria de isolamento e fronteiras protegidas (pré- e pós-gates):**
   - `git diff --name-only <pre_T6_commit>..<candidate_T6>` (onde `<pre_T6_commit> == <candidate_T6>^`) retorna exatamente `contracts/udh-api.openapi.json` e `tests/test_openapi_contract.py`.
   - `git diff main -- bootstrap/slice1 udh/__main__.py udh/operator.py udh/core/policy.py udh/core/domain.py udh/execution/gateway.py pyproject.toml bin scripts` é vazio.
   - `git diff --name-only main -- runtime/` retorna exatamente `runtime/opencode-image-manifest.json` e `runtime/provision-image-manifest.json` com os digests da emenda T4 aprovada.
   - `frontend/` não existe; (a) `git status --short` permanece limpo (zero `oom` ou arquivo não rastreado); e (b) na cópia limpa de verificação, `find . -path './.git' -prune -o -name '*.pyc' -print` retorna vazio (zero bytecode gerado).
2. **Guarda estrutural e CLI (cópia limpa):**
   - `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure` → **`21/21` PASS**, `0` skips.
3. **Contrato OpenAPI `1.0.0` (focado):**
   - `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test -- tests.test_openapi_contract` → **`4/4` PASS**, `0` skips, comprovando `openapi == "3.1.0"`, `info.version == "1.0.0"`, **`85` rotas / `92` operações HTTP** em paridade com `API_ROUTE_SPECS`, todos os `$ref` válidos, variantes fechadas de jobs/dependências e validação ao vivo de respostas. Registrar o SHA-256 final de `contracts/udh-api.openapi.json`.
4. **Suíte complementar completa (`0` skips, cópia limpa):**
   - Pré-requisitos de ambiente: Node local compatível no `PATH` (ex.: `v26.13.0` persistente do host ou `22.23.3`), OpenSpec `2.1.1` offline via `UDH_TEST_OPENSPEC=<caminho-openspec>` com o executável/symlink `node` co-localizado em `Path(UDH_TEST_OPENSPEC).parent` (preferindo a instalação persistente do host quando disponível; se reconstruído a partir do cache npm local em `/tmp`, garantir `node` em `.bin`, sem adicionar dependência ao projeto; se indisponível, relatar honestamente e não declarar `0` skips), `UDH_TEST_DISCOVERY_PI=1` e `TMPDIR=/tmp`.
   - Executar os **mesmos `549` casos únicos** (em `55` módulos) descobertos por `python3 -m unittest discover -s tests` (`scripts/dev.py test`), garantindo que `tests.test_repo_structure` e `tests.test_app_cli` rodem antes do teste de POC que gera o marcador `oom` do Podman no cwd, e verificando programaticamente a igualdade exata do conjunto de casos contra o `discover`:
   - Resultado obrigatório: **`549/549` PASS**, `0` falhas, `0` erros, **`0` skips**.
5. **Preflight / conformance multi-agente:**
   - `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py conformance` e `PYTHONDONTWRITEBYTECODE=1 ./bin/udh doctor --conformance` → **`READY`**, `pi: PASS`, `opencode: PASS`, `policy_v2_sha256() == d06d749702fccfa89015fdb807b15667a46e0770188b1259e210c92db7645478`.
6. **POCs fundacionais (`POC-01`–`POC-04`):**
   - `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py pocs` → **`4/4` PASS**, `0` falhas, `0` skips (remover eventual marcador temporário `oom` se executado fora de cópia descartável).
7. **Regressão de aceite selado congelado (`bootstrap/slice1/`, selos `v1`, `v2`, `v5`, `v6`):**
   - Executar os quatro selos **em série**, com os executores e limites de tempo originais inalterados, sobre um clone Git local limpo (ex.: tmpfs) no SHA exato do candidato T6:
   - Resultado obrigatório: **`50/50` ATs únicos PASS** (`v1` `10/10` / `49` chamadas, `v2` `11/11` / `55` chamadas, `v5` `13/13` / `171` chamadas, `v6` `16/16` / `439` chamadas; total **`714` chamadas auditadas**), **`0` falhas, `0` erros, `0` skips, `0` falhas de infraestrutura**, `temporary_removed: true` nos 4 selos e remoção integral do clone e diretórios temporários após coletar hashes/resumos.
8. **Revisão independente final R2/F-02 (subagente/sessão limpa, somente leitura):**
   - Auditar o incremento isolado `<pre_T6_commit>..<candidate_T6>` (2 arquivos), o recorte completo do Change 10 (`5ebf960..<candidate_T6>`) **e** o diff total contra `main` (`07f08e9..<candidate_T6>`, registrando explicitamente que `07f08e9..5ebf960` é o commit prévio de governança T0 já na linhagem da branch):
     - confirmar lista fechada do candidato, preservação de arquivos congelados/protegidos, limites da emenda OCI T4, ausência de `frontend/`, `dependencies = []`, `AGENTS.md` inalterado desde `5ebf960` e preservação de `B1.7`/`B3.6`/`a-<24hex>.localhost`/`DEF-04`;
     - conferir integridade/paridade de `contracts/udh-api.openapi.json` (`1.0.0`, `85/92`) e os hashes/contagens dos relatórios dos gates de T6;
     - reexecutar independentemente, em cópia limpa, ao menos `scripts/dev.py structure` (`21/21`) e `tests.test_openapi_contract` (`4/4`) — e reexecutar a suíte complementar caso identifique qualquer divergência ou suspeita;
     - veredito obrigatório: **`PASS`** (`BLOCKER: 0`, `MAJOR: 0`, `MINOR: 0` no recorte T6 e `0 BLOCKER` / `0 MAJOR` no diff consolidado `main..<candidate_T6>`), sem alterar nenhum arquivo do projeto.
9. **Registro de evidências, fechamento documental e reverificação pós-docs:**
   - Gravar `openspec/changes/http-api-full-backend-exposure/verification-summary.json` validando `wc -c <= 32768` (`<= 32 KiB`), com `increment: "T6"`, `candidate`, `base_main`, `openapi` (`1.0.0`, `85/92`, `sha256`), hashes e contagens de todos os gates de T6, resultado R2/F-02 final, resumo compacto dos incrementos anteriores (`T1`–`T5`), incidentes/limitações conhecidas preservados, `merge_readiness: "READY_FOR_HUMAN_APPROVAL"` e `human_approval.integration_in_main: false`.
   - Sincronizar os documentos da Fase 3, conferindo `STATE.md` (`<= 60` linhas e `<= 450` palavras) e `MEMORY.md` (`<= 35` linhas e `<= 300` palavras).
   - Sobre o commit de fechamento documental, reexecutar em cópia limpa:
     - `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure` (`21/21` PASS — valida os 7 arquivos de `ACTIVE_DOC_PATHS`);
     - `PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py test -- tests.test_openapi_contract` (`4/4` PASS); e
     - checagem complementar somente leitura (Python inline, sem editar `tests/test_repo_structure.py`) confirmando zero links Markdown locais quebrados nos arquivos editados de `openspec/changes/http-api-full-backend-exposure/*.md` e `docs/frontend/*.md`.
10. **Integração em `main` (somente após Portão Humano 2):**
    - **SHA pronto:** `<ready_T6_head>` é o SHA exato do commit de fechamento documental aprovado nos gates do item 9, apresentado ao humano com `READY_FOR_HUMAN_APPROVAL`. O Portão 2 deve referenciar esse SHA e autoriza somente o registro abaixo, seu fast-forward e a comprovação documental posterior; não autoriza novo código.
    - **Registro anterior ao merge, ainda na branch dedicada:** sobre `<ready_T6_head>`, criar um commit modificando **somente** `verification-summary.json`: data/texto/referência da aprovação do Portão 2, `human_approval.integration_in_main: true` e `merge_readiness: "APPROVED_FOR_FAST_FORWARD"`. Manter avisos de integração pendente e `AGENTS.md` inalterados. Definir `<approved_merge_head>` como o SHA desse commit autorizado pelo Portão 2; seu pai deve ser `<ready_T6_head>`, seu diff deve se limitar aos campos de aprovação acima e o candidato de implementação continua sendo `<candidate_T6>`. Não registrar `MERGED_TO_MAIN` nesta etapa.
    - **Pré-condições e verificação do registro:** conferir árvore limpa, `git rev-parse main == 07f08e9ccdc51f6f898c87907e6370753cb44711` e HEAD da branch igual a `<approved_merge_head>`. Validar resumo `<= 32768` bytes, limites de `STATE.md`/`MEMORY.md`, `scripts/dev.py structure` (`21/21`), foco `tests.test_openapi_contract` (`4/4`) e links Markdown locais editados fora de `ACTIVE_DOC_PATHS`, em cópia limpa, sem bytecode.
    - **Operação e prova:** executar `git checkout main` e `git merge --ff-only feat/change10-http-api-full-backend-exposure`, confirmar código de saída zero, árvore limpa e `git rev-parse main == <approved_merge_head>`. Se a pré-condição, verificação ou operação falhar, parar e relatar: integração permanece pendente, preservando `APPROVED_FOR_FAST_FORWARD` e sem atualizar `AGENTS.md` ou anunciar merge concluído. Não forçar nem reescrever `main`.
    - **Comprovação posterior ao merge:** somente após essa prova, criar em `main` um novo commit documental, `<post_merge_docs_commit>`, com pai `<approved_merge_head>`, limitado aos documentos permitidos da Fase 3. Atualizar `merge_readiness: "MERGED_TO_MAIN"`, gravar a referência `<approved_merge_head>` como SHA efetivamente integrado, reconciliar avisos de "na branch / sem integração" inclusive nos três documentos de `docs/frontend/` e atualizar enxutamente `AGENTS.md:Marco atual` para Changes 1–10 + OpenAPI `1.0.0`. Não alterar código, contrato, testes ou manifestos; a branch de desenvolvimento pode permanecer em `<approved_merge_head>`.
    - **Checagens finais:** sobre `<post_merge_docs_commit>`, conferir árvore limpa e HEAD de `main`, pai e lista fechada do commit documental; repetir limites de bytes/linhas/palavras, guarda estrutural `21/21`, foco OpenAPI `4/4`, links locais fora de `ACTIVE_DOC_PATHS` e ausência de `.pyc`, em cópia limpa. O código/contrato/testes devem continuar idênticos ao candidato T6 verificado. Se uma checagem pós-merge falhar, preservar o fato de que o fast-forward ocorreu, relatar a falha documental e impedir tag/publicação até corrigi-la dentro do escopo e revalidar; não rotular a integração já ocorrida como pendente nem executar rollback destrutivo.
    - Criar tag anotada e/ou fazer `git push` apenas se explicitamente solicitado/autorizado pelo usuário.

---

## 4. Fora de Escopo, Riscos e Suposições

- **Fora de escopo:** criação de `frontend/` (reservado para Change 11+ em worktree dedicada), novas rotas HTTP (`FE-23`–`FE-27`), alterações em `udh/**`, resolução das dívidas `MINOR` de T2/T3, novos provedores/egress público PyPI, SSE/WebSocket, `UX-04`, `Codex`, `Memorix`, `LLM Judge`, instalador ou novos re-pins de imagens OCI.
- **Riscos principais e mitigações:**
  1. *Intermitência de runtime/Podman na suíte completa (como `AGENT_STREAM_INTERRUPTED` vista na T5):* nunca ajustar testes, limites ou ocultar falha; relatar integralmente log, SHA-256 e diagnóstico antes de qualquer decisão.
  2. *Configuração de Node e OpenSpec offline:* validar `node --version`, `UDH_TEST_OPENSPEC` e a presença de `node` em `Path(UDH_TEST_OPENSPEC).parent` antes da full (preferindo a instalação persistente do host ou garantindo `node` no `.bin` ao reconstruir em `/tmp` pelo cache npm local), sem alterar dependências do repositório.
  3. *Estouro de limite de `verification-summary.json` (`> 32 KiB`) ou de `STATE.md`/`MEMORY.md`:* compactar `previous_increments` mantendo hashes/referências verificáveis e validar com `wc -c` e `wc -l -w` antes do commit.
  4. *Regressão documental em links Markdown locais:* rodar `scripts/dev.py structure` (que cobre os 7 arquivos de `ACTIVE_DOC_PATHS`) somado à checagem complementar somente leitura de links locais nos arquivos editados sob `openspec/changes/http-api-full-backend-exposure/` e `docs/frontend/`.
- **Suposições:** Debian 13 nativo rootless com as 4 imagens OCI fixadas já presentes no armazenamento local do Podman; `main` permanece inalterada em `07f08e9ccdc51f6f898c87907e6370753cb44711` durante a execução de T6.

---

## 5. Registro de Revisão Documental e Aprovação Humana

- **Revisão documental independente R2/F-02 (rodada 1, 11/12/2026):** `CHANGES` (`0 BLOCKER`, `2 MAJOR`, `5 MINOR`), em subagente limpo somente leitura. Achados incorporados nesta revisão: contagem corrigida de `tests.test_openapi_contract` (`4/4`), explicitação da linhagem T0 (`07f08e9..5ebf960`) e reconciliação de `tasks.md`, definição exata de `<pre_T6_commit> == <candidate_T6>^`, checagem complementar de links Markdown fora de `ACTIVE_DOC_PATHS`, verificação explícita de zero `.pyc` além de `git status --short`, co-localização de `node` em `Path(UDH_TEST_OPENSPEC).parent` e escopo completo de reconciliação de `docs/frontend/*` e do Gate 10 pós-Portão Humano 2.
- **Tentativa de revalidação documental (rodada 2 do agente anterior):** não concluída; nenhum `PASS` inferido da falha técnica relatada na retomada.
- **Revalidação retomada em subagente limpo (11/12/2026):** `CHANGES` (`0 BLOCKER`, `1 MAJOR`, `0 MINOR`): o estado integrado era gravado antes do merge. Correção incorporada: aprovação documental prévia, fast-forward com prova de SHA e commit documental posterior em `main`, com semântica explícita para falhas pré- e pós-merge. Revalidação final em novo subagente limpo: **PASS, 0 BLOCKER, 0 MAJOR, 0 MINOR**, sem alterações pelo revisor. SHA-256 da versão substantiva revalidada, antes de registrar este parecer: `c5c98bd9d749ae04170fc2206f5c501b54307d99b74b153aee8011979ec4ab2b`. Gates de implementação T6 não executados; o parecer documental não concede o Portão 1 nem o Portão 2.
- **Validação da Fase 1 documental (11/12/2026):** estrutura/CLI `21/21` e contrato vigente `4/4` PASS em cópia limpa, zero skips; links locais editados válidos e zero `.pyc`. OpenAPI permanece `0.10.0-t5`; não equivale aos gates de implementação T6.
- **Portão Humano 1 (implementação e gates T6):** aprovado em 11/12/2026, resposta humana explícita “sim, aprovado”; autoriza Fases 2–3 na branch, sem integração em main.
- **Portão Humano 2 (integração fast-forward em `main`):** aprovado em 12/12/2026 (“Sim, aprovo!”), fechamento `e110cdad6697da7cd954edd3b4876ab638130b68`; registro e SHA integrado `e654da2d3f0d6d22bb9e11cbc9b31548f6add6c6`. Fast-forward comprovado, árvore limpa antes da documentação posterior.

## 6. Evidências de execução do Portão 1 (12/12/2026)

- Candidato `bbee89689fbabe907321c3092b2358f998347382`, pai direto `<pre_T6_commit>` `b995e639ad9778ab32552a64d5f56183d288edc6`; diff restrito aos dois arquivos permitidos, sem mudanças semânticas além dos metadados especificados.
- OpenAPI 1.0.0, 85 rotas/92 operações, SHA-256 `fa5701ac73c4fe57276d45b15e4570075a2e2306c87dc0f1ca18f6c94285fea9`.
- Estrutura 21/21, contrato 4/4, full 549/549 (0 skips; igualdade de casos com discovery), conformance READY nas duas entradas, POCs 4/4, selados 50 ATs únicos/714 chamadas/0 infra na rodada aprovada, temporários e clone removidos. R2/F-02 de código independente PASS; verificação independente e hashes no [resumo T6](verification-summary.json).
- Incidentes preservados: primeira full 548/549 (espera de recibo), tentativa isolada inicialmente com erro de import da fixture; primeiras execuções v1/v5 rejeitadas por infraestrutura/auditoria. Causas específicas não determinadas; registros específicos dessas tentativas seladas não ficaram disponíveis. Isolado/full nova e selos posteriores passaram sem mudanças de fontes/testes/limites; sem alegar estabilização comprovada.
- Documentos frontend reconciliados, incluindo CAP-18, digests T4 e FE-11–FE-22/FE-28; FE-23–FE-27 continuam fora do escopo. AGENTS.md preservado desde T0; REPO-STRUCTURE.md já corresponde aos 11 módulos web. No fechamento do Portão 1, integração pendente; Portão 2 posteriormente aprovado e fast-forward comprovado em `e654da2`. Sem push/tag nesta autorização.
- Fechamento documental pré-commit: estrutura 21/21, OpenAPI 4/4, 201 links locais válidos, zero `.pyc`; STATE 23 linhas/317 palavras, MEMORY 16/234. Resumo abaixo de 32 KiB. O commit de fechamento é reverificado em cópia limpa antes da apresentação do Portão 2.

## 7. Comprovação do Portão 2 (12/12/2026)

- Fechamento aprovado: `e110cdad6697da7cd954edd3b4876ab638130b68`. Registro de aprovação e SHA integrado: `e654da2d3f0d6d22bb9e11cbc9b31548f6add6c6`; pai direto igual ao fechamento aprovado e diff restrito aos campos de aprovação do resumo.
- Pré-merge: estrutura 21/21, OpenAPI 4/4, 219 links locais válidos, zero bytecode, árvore limpa e base main `07f08e9`. `git merge --ff-only` executado com sucesso e main igual ao SHA aprovado. Somente após essa prova foram registrados MERGED_TO_MAIN e o novo Marco atual de AGENTS.md.
- Commit posterior limitado aos documentos da Fase 3, sem alterar fontes, contrato, testes ou runtime. Verificação final em cópia limpa antes da entrega; nenhum push/tag executado.
