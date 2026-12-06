# Delta T4 — Skill de segurança e contexto de revisão (`SKILL-02` / `C8-04`)

**Estado:** o usuário aprovou avançar com T4. Este contrato detalhado segue para revisão documental independente R2/F-02 e aprovação humana da versão revisada antes da implementação. Os registros ficam em [tasks.md](tasks.md).

**Base:** [proposta do Change 8](proposal.md), ADR-005, ADR-009, ADR-011, ADR-021, DELTA-01, DELTA-02, F-02 e §6 do [baseline normativo](../../../Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md), e os deltas de [T2](t2-pdf-offline-extraction.md) e [T3](t3-authorized-skill-catalog.md).

## 1. Proveniência e custódia

O ZIP fornecido pelo usuário está na raiz da árvore de trabalho. Foi conferido em memória como arquivo de 12.685 bytes, SHA-256 `527447ff45ba8e7c1abf5fafb33f7110e8310272da0b1869a76d11f9e5005ff2`. Seu `SKILL.md` interno tem 4.078 bytes e SHA-256 `ec77857d5531366580d5b4249c0fe9be68aead02efd00a1572266123fecd24e7`. Ambos coincidem com o §6. O ZIP histórico sem as correções e arquivos homônimos de outras origens ficam fora da incorporação. O pacote corrigido fica intacto e fora do Git, inclusive após a incorporação.

Depois da aprovação, materializar sob `openspec/changes/docs-and-authorized-skills/skills/security-best-practices/` apenas os treze arquivos abaixo, com os caminhos idênticos dentro da raiz escolhida. Conferir SHA-256 e tamanho do ZIP antes de abri-lo. Conferir o conjunto exato de nomes e sua unicidade, tipos regulares, tamanhos declarados e lidos e CRC da leitura. Mapear cada entrada para um destino fixo desta tabela, sem `extractall`, sem seguir links no destino e sem ler o ZIP em produção. Conferir o conjunto e todos os hashes finais antes de preparar o commit. A preparação usa leitura limitada por entrada (máximo 8.192 bytes) e por pacote descomprimido (máximo 32.768 bytes). Preservar UTF-8/LF e acrescentar uma regra `text eol=lf` apenas para os Markdown desta árvore.

As três derivações propostas têm substituições exatas sobre bytes. Em `SKILL.md`, substituir `openspec/config.yaml -> context` por `openspec/project.md` uma vez. Em `references/python-general-backend-security.md`, substituir `ping -n 1 ` por `ping -c 1 ` e `"ping", "-n", "1"` por `"ping", "-c", "1"`, uma vez cada. Em `references/javascript-general-web-frontend-security.md`, substituir `if (url.origin !== location.origin) throw` por `if (url.origin !== location.origin || url.protocol !== location.protocol) throw` e `window.location.assign(url.pathname + url.search + url.hash);` por `window.location.assign(url.href);`, uma vez cada. Assim, a navegação recebe a URL absoluta após a verificação de origem e protocolo. Os outros membros reproduzem os bytes do ZIP.

| Membro relativo a `security-best-practices/` | Bytes finais | SHA-256 final |
|---|---:|---|
| `SKILL.md` | 4.066 | `786a5d4ce40f086f7b7c2bc38c6e9b0f77ad280c158c706aa1de8117f6661013` |
| `references/golang-general-backend-security.md` | 928 | `c5e440d4e64a5b3911284cdf65580d02574f3c47d430b9c515a6d36c3dbf13b1` |
| `references/javascript-express-web-server-security.md` | 1.231 | `9384b287e09ba3ff1e13c836edf3c25b8f4d45a05d8b314d078d479800ad5a4f` |
| `references/javascript-general-web-frontend-security.md` | 1.100 | `384bce57d8e6ae7fa8cd96e022e0679dae64b352d6d14c591a15a7157c21a193` |
| `references/javascript-jquery-web-frontend-security.md` | 733 | `838cdac03e3cca1951add648e884f5b4953ccacf3dba09598982a578eb81f623` |
| `references/javascript-typescript-nextjs-web-server-security.md` | 1.078 | `011c6a2c470e02df29ab8dd404ec065ff4cd384f75038845d7f443c1b323b548` |
| `references/javascript-typescript-react-web-frontend-security.md` | 915 | `262ba2630b2c651738de17e8bbeeb3ffd712044751a65bfc0eb40ce41e79fe36` |
| `references/javascript-typescript-vue-web-frontend-security.md` | 720 | `b921c0795d605f5e302aeafada0d26e60c16f0453e97294ca3387c39765a705d` |
| `references/python-data-science-security.md` | 2.161 | `1c0e6c42f9e4fa6ecdf7945fef53795d5602803ea6a46790a31b042c3bd335f0` |
| `references/python-django-web-server-security.md` | 1.283 | `bc21443d8db43e8f9e6cc91571557fc70600dabcbb217c3b472fc15ce6daeb1e` |
| `references/python-fastapi-web-server-security.md` | 2.342 | `4f6261845019a7313303ccb630d5e07fbfdb60eaaa692003d921cd1aab11708c` |
| `references/python-flask-web-server-security.md` | 1.305 | `644e403f0820490d06b6f2093370ac7c75438c56892e4d9b04553ef6df9cb54d` |
| `references/python-general-backend-security.md` | 1.956 | `ab39f2f9bfb21b198365d72d974022ed0d7c0cf723d1ecc2bd1b992ecc2ac4e7` |

O membro original de Python geral tem SHA-256 `ccf4e70aa0d5d71625e8e03e2128f017ed8f29aeb0e2e8bd8aac939a3f39e27a`. O membro original de frontend geral tem SHA-256 `b30beb842ef2bec962d193ab4c4e37e65981b681af4c03c8788a5dfef6ccf5fb`. A proveniência identifica os bytes fornecidos e as três derivações locais. O arquivo não contém licença própria.

## 2. Seleção e verificação pelo catálogo

- Acrescentar `security-best-practices` à allowlist de `udh.skill_catalog`, fase `REVIEW`, com os perfis explícitos `python3-stdlib-web-v1` e `python3-wheels-web-v1`, já conhecidos pelo Core. Ambos selecionam exatamente `references/python-general-backend-security.md`. Sem perfil, com outro perfil ou nas demais fases, a skill não é elegível. As demais referências ficam versionadas para proveniência e verificações documentais e não entram no contexto dos perfis atuais.
- `load_skill` devolve `LoadedSkill` com o campo final `references` imutável, padrão `()`. Cada referência contém o caminho relativo POSIX ao repositório, SHA-256, tamanho, texto e a mesma fronteira `untrusted` da skill. Carregar a raiz e a referência pinadas pelo catálogo por meio do leitor ancorado de T3, com seus limites, precedência de erros e revalidação. Falhar antes de devolver qualquer resultado se um componente previsto estiver ausente, fora do padrão ou adulterado. Nenhum caminho relativo ou pin vem do texto da skill. A rota interna de override de T3 continua destinada somente à adaptação de descoberta. Se o ID de segurança for elegível para a fase e o perfil, a tentativa de override falha com `SKILL_NOT_ELIGIBLE` antes de validar ou abrir o caminho alternativo.
- Preservar `DISC-01` e a entrada `grill-with-docs-udh`, seus prompts, seleção e ferramentas. Os declarativos dentro dos Markdown ficam subordinados à política do Core. O carregador não segue links, referências textuais, URLs, scripts ou comandos.

## 3. Contexto local para revisão

- Expor `CoreService.review_reference_context(*, stack_profile: str | None = None, docs_root: Path | str | None = None, queries: tuple[DocReadQuery, ...] = ()) -> dict` à chamada Python local do operador/revisor. A fase é sempre `REVIEW`. Servir o envelope somente ao chamador. Esta rota não abre Gateway, invoca agente ou instala skill. A composição fica em `udh/reference_context.py`, usando os leitores de T1–T3. Nenhum endpoint, CLI ou mudança no prompt da descoberta neste recorte.
- `stack_profile=None` omite as skills e permite consulta só de documentos nas plataformas em que o leitor T1/T2 opera. O carregamento de skills continua exigindo as capacidades POSIX de T3 e propaga `SKILL_PLATFORM_UNSUPPORTED` quando ausentes. Se informado, o perfil deve ser `str` exato e um dos dois perfis registrados no catálogo de revisão. O operador informa o perfil e autoriza a raiz explícita de `docs/` do projeto. A rota jamais deriva perfil, raiz ou seletores de Markdown, resposta de agente, diretório corrente ou rede.
- `queries` é tupla de até quatro `DocReadQuery`. Tupla vazia exige `docs_root=None` e não faz descoberta de arquivos. Tupla preenchida exige raiz absoluta terminada em `docs`, validada por T1, sem usar a resolução de links para escolher a raiz. Par inconsistente, tipos ou cardinalidade inválidos retornam `REFERENCE_DOC_SELECTION_INVALID` antes do I/O. Usar `read_project_docs_batch` com `DocBudget(max_files_per_query=4, max_excerpt_chars=4096, max_total_chars=8192)`, demais campos padrão e validadores T1/T2. Erros de leitura mantêm seus códigos. A ordem dos documentos é a das consultas.
- Responder com `phase`, `stack_profile`, `documents` e `skills`. Cada documento usa `DocExcerpt.to_dict()`, com hash integral e citação de linhas ou span de páginas. Cada skill contém `skill_id`, `relative_path`, `sha256`, `size_bytes`, `text`, `trust_boundary` e `references`. Cada referência contém `relative_path`, `sha256`, `size_bytes`, `text` e `trust_boundary`. Skills ordenadas por ID e referências por caminho. Raízes absolutas ficam fora da resposta.
- A rota valida perfil e par raiz/consultas nesta ordem, sem I/O. Depois lê skills e documentos, nessa ordem, e por último verifica o tamanho do envelope em JSON UTF-8 com `ensure_ascii=False` e `separators=(',', ':')`. A subclasse `ReferenceContextError(CoreError)` expõe o código em `reason_code` e em `str(error)`: `REFERENCE_STACK_NOT_SUPPORTED`, `REFERENCE_DOC_SELECTION_INVALID` ou `REFERENCE_CONTEXT_LIMIT_EXCEEDED` (mais de 65.536 bytes). Erros de leitura propagam os tipos e códigos T1–T3.
- Documentos e skills são orientação local marcada como `untrusted`. O envelope complementa o snapshot autoritativo que o revisor reconstrói segundo F-02. A independência continua sendo aferida pelo processo de revisão e confirmação humana. O envelope não produz evidência, não altera autorização, estado, OpenSpec ou política, e não alimenta automaticamente nenhum prompt de sistema. Qualquer falha retorna somente o erro, sem envelope parcial.

## 4. Persistência dos achados

Exercitar a rota independente existente `CoreService.record_managed_ticket_review` com um achado `MEDIUM` resolvido e um `LOW`, no contrato fechado de `review_details`. O relatório integral `REVIEW_REPORT` mantém ambos, mesmo quando o resumo de gravação contém apenas metadados. Usar a rota de aceite gerenciado legado já suportada por `require_legacy_path`, incluindo a operação na versão de banco v13. A integração com runs opt-in de dependências fica fora do recorte.

Registrar o relatório em v8, reabrir a mesma base, migrar até v13, reabrir Core e TrustStore e conferir o mesmo relatório. Exercitar também uma gravação nova em v13 no cenário legado suportado. Localizar a evidência pelo ID em `CoreService.show(run_id).evidence_refs` e recuperar o relatório usando caminho e digest do ledger em `TrustStore.read_evidence`. Conferir tipo `REVIEW_REPORT`, rota `OPERATOR_LOCAL`, commit, digest de artefato, ID e hash do AT oficial, `review_context_ref`, `confirmation_ref` e lista integral de achados. As referências de revisão e confirmação são identificadores fornecidos pelo chamador confiável. Testar retry com a mesma evidência e sem nova linha no ledger, adulteração do relatório e rejeição de achado médio sem resolução pelo gate atual.

A persistência segue a política vigente de aceite, formato de evidência, migrações SQLite `v1–v13` e estado operacional do run. Relatório preliminar, Judge e novos fluxos de triagem ficam fora deste recorte.

## 5. Arquivos permitidos e verificações

| Incremento | Arquivos permitidos no candidato | Critério verificável |
|---|---|---|
| T4.1 — Incorporação | `.gitattributes`, exatamente os treze Markdown de §1, `tests/test_security_skill_assets.py` | Conferir hashes, tamanhos e LF de todo o conjunto em checkout limpo. Verificar ausência de `tools/dev.py loop` e os dois alinhamentos residuais. |
| T4.2 — Allowlist e contexto | `udh/skill_catalog.py`, `udh/reference_context.py`, `udh/service.py`, `tests/test_skill_catalog.py`, `tests/test_review_reference_context.py` | Matriz fase/perfil com um ID realmente desconhecido, `SKILL_NOT_ELIGIBLE` para a skill de segurança fora de fase/perfil e override indevido, recuperação de exatamente uma referência para os dois perfis e falha sem resultado por adulteração, link ou ausência dessa referência. Exercitar o método do Core com MD/TXT/PDF, limites, seleção explícita, documentação hostil mantida como dados e ausência de gravações ou abertura de rede, inclusive em falha. |
| T4.3 — Correção dos exemplos e persistência | `tests/test_security_skill_assets.py`, `tests/test_managed_ticket_acceptance.py` | Para JavaScript, testar rejeição de URL externa, aceitação de caminho interno e origem do destino efetivamente entregue à navegação simulada. Para cada um dos dois exemplos Python, Flask e ciência de dados, testar um caminho aceito e rejeição de diretório irmão de mesmo prefixo. Comprovar persistência integral dos achados de §4. |

Para os exemplos, testar os trechos corrigidos identificados pelo arquivo e hash. Permitir somente as expressões defensivas conhecidas em fixture offline. JavaScript usa o Node já usado pelo ambiente OpenSpec e um objeto `location` fictício, sem navegação. Para Python, extrair e conferir a AST da expressão de contenção, exercitando o predicado com `pathlib` e fixtures locais, sem executar o Markdown ou as demais instruções. Sem novas dependências no Core. Testes focados no Linux/WSL2:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v \
  tests.test_security_skill_assets tests.test_skill_catalog \
  tests.test_review_reference_context tests.test_managed_ticket_acceptance \
  tests.test_discovery_flow tests.test_project_docs
```

Registrar versões, skips condicionais e resultados em `tasks.md`, além de revisão de código independente sobre o candidato. Preservar o bootstrap, AT protegidos, manifests OCI, runtime, núcleo de política e arquivos históricos. Após T4, executar os gates amplos já previstos no fechamento do Change 8 e produzir o resumo compacto antes de integrar em `main`.

## 6. Correção de portabilidade da consulta sem skills

O usuário autorizou o ajuste decorrente da revisão de fechamento para cumprir o §3 também no Windows nativo. O escopo acrescenta `udh/trust_store.py` e `udh/package_store.py` aos arquivos permitidos de T4.2. Em `udh/service.py`, os módulos de diagnóstico e descoberta passam a ser importados nas respectivas operações. Os dois módulos de armazenamento importam `fcntl` nas operações de auditoria e bloqueio que o exigem. A ordem de validação, as flags e os bloqueios POSIX ficam preservados.

A suíte `tests.test_review_reference_context` deve importar o Core e passar no Windows para a chamada pública com MD, TXT e PDF e `stack_profile=None`. A suíte exercita também a propagação de `SKILL_PLATFORM_UNSUPPORTED`. Somente o cenário que carrega uma skill verificada exige POSIX. A regressão Linux cobre as mesmas operações de diagnóstico, descoberta, auditoria e bloqueio da rodada de fechamento.
