# Delta T3 — Cofre Local de Provedores/Credenciais e Endpoints `/api/settings/providers*` (`B1.5` / `§21.2` / `C9-03`)

- **Estado:** **Aprovado, implementado e verificado** (`081692d` + `5038e71`, `18/18` estrutura, `458/458` complementares `0` skips, R2/F-02 `PASS` `0/0/0`).
- **Branch dedicada:** `feat/change9-core-api-hardening-jobs-and-providers`
- **Base:** [proposta do Change 9](proposal.md), [lista de tarefas](tasks.md), [Delta T2](t2-async-jobs-and-events.md), [baseline normativo rastreado](../../../docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md) (`B1.3`, `B1.5`, `B1.7`, `§21.2`, `ADR-007`, `ADR-018`, `ADR-025`, `DEF-04`), [governança do projeto](../../project.md) e [contrato estrutural](../../../docs/architecture/REPO-STRUCTURE.md).
- **Referências de código/contrato atuais:** [`udh/execution/gateway.py`](../../../udh/execution/gateway.py), [`udh/execution/doctor.py`](../../../udh/execution/doctor.py), [`udh/core/service.py`](../../../udh/core/service.py), [`udh/web/server.py`](../../../udh/web/server.py) e [`contracts/udh-api.openapi.json`](../../../contracts/udh-api.openapi.json).

---

## 1. Decisão arquitetural, recorte e arquivos permitidos

### 1.1 Decisão arquitetural (Decisão 4 aprovada)

Adota-se um cofre local dedicado em `udh/execution/providers.py` (**100% Python 3 stdlib**, zero dependências externas) que gerencia configuração e credenciais **exclusivamente** dos **3 backends reais já suportados** pelo [`InferenceGateway`](../../../udh/execution/gateway.py):

1. `local_discovery` — inferência local compatível com OpenAI (Ollama) restrita a loopback `127.0.0.1:<port>` (padrão `11434`, rota `/v1/models`, sem chave de API, anti-SSRF sem host arbitrário).
2. `openrouter_free` — host fixo `openrouter.ai` (rota `/api/v1/models`), modelos com sufixo `:free` e preço zero comprovado em todos os campos de `pricing`; exige `api_key` pessoal armazenada no cofre.
3. `opencode_zen_free` — host fixo `opencode.ai` (rota `/zen/v1/models`), modelos com sufixo `-free` e custo zero; aceita modo explícito `use_public_token: true` (`'public'`) ou `api_key` pessoal armazenada no cofre.

Invariantes normativas atendidas:
- **Segregação (`B1.5`, `§21.2`):** credenciais permanecem fora do banco SQLite, fora do workspace do projeto e fora do Git (em diretório isolado com modo `0700` e arquivo `0600` sob `$XDG_CONFIG_HOME/udh/credentials` ou diretório vinculado à `TrustStore` quando configurado pelo servidor), jamais injetadas em processos de agente nem expostas em texto claro.
- **Preservação de `Policy v2` (`§2.3` da proposta):** `udh/core/policy.py` permanece rigorosamente intocada; `doctor` marca provedor com falha de autenticação/configuração/endpoint como `INDISPONÍVEL` (`LIMITED` → `READY_WITH_LIMITS`) e cofre adulterado como `NOT_READY`, sem alterar `policy_v2_sha256()`.
- **Zero provedores pagos, zero novos hosts e zero alteração de schema SQLite (`v1–v13`).**

### 1.2 Arquivos permitidos para implementação de T3

- **Novos:**
  - `udh/execution/providers.py` *(cofre `ProviderCredentialStore`, validação por provedor, `secret_resolver`, teste offline/injetável de conectividade/autenticação e redação `DEF-04`)*
  - `tests/test_providers_and_credentials.py` *(suíte 100% offline com `connection_factory` injetável cobrindo segurança do cofre, validação por provedor, `DEF-04`, integração `InferenceGateway`, `doctor`, endpoints HTTP `/api/settings/providers*` e `B1.7`)*
- **Modificados:**
  - [`udh/execution/doctor.py`](../../../udh/execution/doctor.py) *(parâmetros opcionais retrocompatíveis `provider_store` / `credentials_dir` e checagem `id='providers'` para estado `INDISPONÍVEL` / adulteração)*
  - [`udh/core/service.py`](../../../udh/core/service.py) *(repassar `provider_store` / `credentials_dir` opcionais em `CoreService.doctor`)*
  - [`udh/web/server.py`](../../../udh/web/server.py) *(integrar `ProviderCredentialStore` em `GuidedWebServer`, rotas `/api/settings/providers`, `/api/settings/providers/{provider_id}` `PUT`/`DELETE` e `/api/settings/providers/{provider_id}/test`, `include_providers` em `GET /api/doctor`, detecção automática quando houver cofre em disco, atualização de `API_ROUTE_SPECS` e mapeamento HTTP de `ProviderNotFoundError`/`ProviderVaultError`)*
  - [`contracts/udh-api.openapi.json`](../../../contracts/udh-api.openapi.json) *(adição dos endpoints `/api/settings/providers*`, parâmetro `include_providers` em `/api/doctor`, esquemas fechados de provedores e atualização para `0.9.0-t3`)*
  - [`tests/test_openapi_contract.py`](../../../tests/test_openapi_contract.py) *(validação de paridade das 21 rotas / 24 operações e respostas ao vivo de `/api/settings/providers*`)*

### 1.3 Arquivos e fronteiras protegidas (PROIBIDO ALTERAR em T3)

- `bootstrap/slice1/**` e selos `v1–v6`;
- `udh/__main__.py`, `udh/operator.py`, `udh/core/policy.py`, `udh/core/domain.py`, `udh/core/store.py`, `udh/core/migrations.py`, `udh/core/transitions.py`, `udh/core/trust_store.py`;
- [`udh/execution/gateway.py`](../../../udh/execution/gateway.py), `udh/execution/runtime.py`, `udh/execution/executor.py`, `udh/delivery/*`, `udh/web/jobs.py`, `udh/web/ui.py`, `udh/web/__init__.py`, `udh/web/__main__.py`, `udh/app.py`;
- `runtime/*.json` e os 4 arquivos baseline/históricos protegidos por SHA-256;
- `frontend/` (proibido criar nesta etapa; reservado ao futuro Change 10+ em worktree dedicada);
- Proibidos rede aberta ou credenciais reais em testes automatizados (`connection_factory` injetável é obrigatório para testes HTTP upstream).

---

## 2. Exceções, classificação de erros e sigilo `DEF-04` / `ADR-025`

### 2.1 Exceções em `udh/execution/providers.py` (subclasses de `CoreError`)

| Exceção | Mapeamento HTTP em `_handle_ui` | `reason_code` | `category` (`ADR-025`) | Quando ocorre |
|---|---|---|---|---|
| `ProviderNotFoundError(CoreError)` | `404` | `PROVIDER_NOT_FOUND` | `FUNCTIONAL_FAILURE` | `provider_id` fora de `VALID_PROVIDER_IDS` |
| `ProviderVaultError(CoreError)` | `exc.status_code` (`403` ou `409`) | `exc.reason_code` | `'POLICY_VIOLATION'` (`403`) ou `'FUNCTIONAL_FAILURE'` (`409`) | Violação de symlink/permissão/UID/caminho proibido (`403`) ou arquivo corrompido/excedendo limite (`409`) |

> **Precedência em [`udh/web/server.py`](../../../udh/web/server.py)`._handle_ui`:** capturar `ProviderNotFoundError` e `ProviderVaultError` **antes** de `CoreError` (`400 CORE_CONTRACT_ERROR`). Rotas fora do padrão `/api/settings/providers/{provider_id}` continuam devolvendo `404 NOT_FOUND` (ex.: segmentos extras inválidos).

### 2.2 Códigos fechados (`reason_code`)

- **Cofre (`ProviderVaultError`):**
  - `PROVIDER_VAULT_PATH_FORBIDDEN` (`403`, `POLICY_VIOLATION`): caminho contém `.git` ou reside dentro/igual a `forbidden_roots`.
  - `PROVIDER_VAULT_SYMLINK_FORBIDDEN` (`403`, `POLICY_VIOLATION`): diretório raiz do cofre ou arquivo `providers.v1.json` é symlink ou não é diretório/arquivo regular (`O_NOFOLLOW` / `S_ISDIR` / `S_ISREG` / `st_nlink != 1`).
  - `PROVIDER_VAULT_INSECURE_PERMISSIONS` (`403`, `POLICY_VIOLATION`): permissões POSIX do diretório ou do arquivo expõem bits de grupo ou terceiros (`mode & 0o077 != 0`).
  - `PROVIDER_VAULT_OWNER_MISMATCH` (`403`, `POLICY_VIOLATION`): `st_uid != os.getuid()`.
  - `PROVIDER_VAULT_CORRUPT` (`409`, `FUNCTIONAL_FAILURE`): JSON inválido, chaves duplicadas, constantes `NaN`/`Infinity`, `schema_version != 1` ou estrutura incompatível.
  - `PROVIDER_VAULT_TOO_LARGE` (`409`, `FUNCTIONAL_FAILURE`): tamanho do cofre excede `MAX_VAULT_BYTES` (`65536` bytes).
- **Diagnóstico e teste de provedor (`test_provider`):**
  - `PROVIDER_READY`: endpoint respondeu `200 OK`, JSON válido, credencial aceita e ao menos um modelo compatível verificado (e o modelo alvo/padrão verificado quando configurado).
  - `PROVIDER_NOT_CONFIGURED`: provedor sem entrada configurada no cofre (`availability='INDISPONÍVEL'`).
  - `PROVIDER_DISABLED`: provedor explicitamente desativado (`enabled=False`, `availability='INDISPONÍVEL'`).
  - `PROVIDER_SECRET_MISSING`: `openrouter_free` ou `opencode_zen_free` em `auth_mode='api_key'` sem segredo armazenado.
  - `PROVIDER_AUTH_FAILED`: resposta upstream `401` ou `403`.
  - `PROVIDER_HTTP_ERROR`: resposta HTTP distinta de `200`/`401`/`403`.
  - `PROVIDER_UNREACHABLE`: falha de conexão / socket / TLS / recusa loopback.
  - `PROVIDER_TIMEOUT`: estouro do prazo monotônico `timeout_seconds` (com aborto explícito do socket upstream).
  - `PROVIDER_INVALID_RESPONSE`: payload não JSON, `NaN`/`Infinity` ou formato sem lista `'data'` válida.
  - `PROVIDER_RESPONSE_TOO_LARGE`: resposta upstream excedeu `MAX_PROVIDER_RESPONSE_BYTES` (`4 MiB`).
  - `PROVIDER_NO_FREE_MODELS`: catálogo respondeu `200`, porém sem modelos válidos/gratuitos suportados pelo provedor.
  - `PROVIDER_MODEL_NOT_FREE_OR_MISSING`: `model` solicitado ou `default_model` ausente ou não comprovado como gratuito no catálogo retornado.
  - `SECRET_ECHO_BLOCKED`: resposta upstream ecoou o segredo pessoal em qualquer janela de bytes (`SecretWindowScanner` / comparação JSON).

### 2.3 Sigilo absoluto (`DEF-04` e `§21.2`)

- **Nunca expor segredos em texto claro nem parciais:** nenhuma resposta JSON (`GET`/`PUT`/`DELETE`/`POST .../test`), cabeçalho HTTP, diagnóstico do `doctor`, cartão `ADR-025`, exceção ou log pode conter a chave `api_key`, nem mesmo prefixos/sufixos mascarados (`sk-...1234`) ou hashes do segredo. O contrato público expõe estritamente `has_secret: bool` e `auth_mode: 'none' | 'public' | 'api_key'`.
- Qualquer texto operacional sanitizado remove caracteres de controle ASCII (`< 0x20` ou `0x7F`), substitui qualquer segredo em memória por `'[REDACTED]'` e trunca para `<= 500` caracteres.
- O parâmetro opcional `redact_tokens` do `JobManager` não armazena chaves de provedores; as rotas `/api/settings/providers*` permanecem síncronas com timeout limitado (`<= 10.0s < SOCKET_TIMEOUT_SECONDS = 15.0s`), e mensagens de `test_provider` nunca interpolam o segredo.

---

## 3. Contrato técnico de `udh/execution/providers.py`

### 3.1 Constantes fechadas

- `VALID_PROVIDER_IDS = ('local_discovery', 'openrouter_free', 'opencode_zen_free')`
- `VALID_PROVIDER_AVAILABILITY = ('NOT_CONFIGURED', 'UNVERIFIED', 'AVAILABLE', 'INDISPONÍVEL')`
- `VALID_AUTH_MODES = ('none', 'public', 'api_key')`
- `PROVIDER_VAULT_FILENAME = 'providers.v1.json'`
- `PROVIDER_VAULT_SCHEMA_VERSION = 1`
- `MAX_VAULT_BYTES = 65536` (`64 KiB`)
- `MAX_PROVIDER_RESPONSE_BYTES = 4 * 1024 * 1024` (`4 MiB`)
- `DEFAULT_LOCAL_DISCOVERY_PORT = 11434`
- `DEFAULT_TEST_TIMEOUT_SECONDS = 5.0` *(faixa estrita `0.05..10.0`, rejeita `bool`, `NaN` e infinitos)*
- `SECRET_RE = re.compile(r'^[A-Za-z0-9._~+/-]{8,1024}=*$')` *(idêntica à [`udh/execution/gateway.py`](../../../udh/execution/gateway.py))*
- `MODEL_ID_RE = re.compile(r'^[A-Za-z0-9._:/-]{1,128}$')`
- Metadados fixos por provedor (tabela somente leitura):
  - `'local_discovery'`: `label='Descoberta Local (Ollama loopback)'`, `mode='local'`, `host='127.0.0.1'`
  - `'openrouter_free'`: `label='OpenRouter Free'`, `mode='cloud_free'`, `host='openrouter.ai'`
  - `'opencode_zen_free'`: `label='OpenCode Zen Free'`, `mode='cloud_free'`, `host='opencode.ai'`

Função auxiliar pública: `default_credentials_dir() -> Path` usa `xdg = os.environ.get('XDG_CONFIG_HOME', '').strip()` e retorna `Path(xdg) / 'udh' / 'credentials'` quando não vazio, ou `Path.home() / '.config' / 'udh' / 'credentials'`, alinhado ao tratamento de `XDG_DATA_HOME` na `TrustStore`.

### 3.2 `ProviderCredentialStore` — Armazenamento seguro, concorrência e escrita atômica

```python
class ProviderCredentialStore:
    def __init__(
        self,
        root_dir: str | Path | None = None,
        *,
        forbidden_roots: Sequence[str | Path] = (),
    )
```

Regras de proteção física e concorrência do cofre (`threading.RLock` interno):
1. **Localização e entrada fail-closed:** rejeita `root_dir` vazio/espaços ou tipo diferente de `str | Path | None` (`CoreError`). Rejeita `'.git'` em qualquer segmento do caminho normalizado (`expanduser()`) e no caminho resolvido dos ancestrais existentes (`resolve()`), além de rejeitar igualdade ou descendência em qualquer entrada resolvida de `forbidden_roots` (ex.: workspace do projeto ou `REPO_ROOT`), levantando `ProviderVaultError(reason_code='PROVIDER_VAULT_PATH_FORBIDDEN', status_code=403)`.
2. **Inicialização e leituras preguiçosas (*lazy*):** `__init__`, `has_vault_on_disk()`, `list_providers()`, `get_provider()` e `secret_resolver()()` **não criam** diretórios nem arquivos no disco.
   - `has_vault_on_disk() -> bool`: retorna `os.path.lexists(self.root)` (retorna `True` inclusive se houver symlink/arquivo suspeito plantado no caminho, garantindo que `doctor` audite e rejeite `PROVIDER_VAULT_SYMLINK_FORBIDDEN`).
3. **Anti-symlink em diretórios pais e endurecimento POSIX na leitura e escrita:**
   - Antes de abrir ou criar o cofre, valida o caminho por `lstat` contra symlinks em `self.root` e nos ancestrais intermediários criados até o ancestral existente mais próximo (rejeitando também `self.root.parent` quando for symlink), além de revalidar `resolve()` contra `'.git'` e `forbidden_roots` após abrir/criar.
   - Se `self.root` existir no disco (via `lexists`): abre via `os.open(self.root, O_RDONLY | O_DIRECTORY | O_NOFOLLOW)`, mapeando `ELOOP`/`ENOTDIR` em `PROVIDER_VAULT_SYMLINK_FORBIDDEN` (`403`) e `EACCES` em `PROVIDER_VAULT_INSECURE_PERMISSIONS` (`403`); checa `os.fstat` (`S_ISDIR`, `st_uid == os.getuid()`, `stat.S_IMODE(st_mode) & 0o077 == 0`).
   - Se `providers.v1.json` existir sob o diretório (checagem com `follow_symlinks=False` via `dir_fd`): abre via `os.open(PROVIDER_VAULT_FILENAME, O_RDONLY | O_NOFOLLOW | O_NONBLOCK, dir_fd=dir_fd)`, mapeando `ELOOP`/`ENOTDIR` em `PROVIDER_VAULT_SYMLINK_FORBIDDEN` (`403`) e `EACCES` em `PROVIDER_VAULT_INSECURE_PERMISSIONS` (`403`); checa `os.fstat` (`S_ISREG`, `st_nlink == 1`, `st_uid == os.getuid()`, `stat.S_IMODE(st_mode) & 0o077 == 0`, `st_size <= MAX_VAULT_BYTES`), lê até `MAX_VAULT_BYTES + 1`, decodifica UTF-8 e valida JSON estrito sem chaves duplicadas e sem `NaN`/`Infinity`, exigindo `schema_version == 1` e estrutura válida (`dict`).
   - **Escrita atômica e proteção contra *lost update*:** sob `self._lock`, cria diretórios pais faltantes dentro da árvore autorizada com modo `0o700` (validando cada etapa anti-symlink e rechecando `resolved` contra `forbidden_roots`), abre `self.root` com `O_RDONLY | O_DIRECTORY | O_NOFOLLOW` e permissões `0o700` (sem bits `0o077`), cria temporário `.tmp-providers-<pid>-<rand>.json` via `os.open(..., O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600, dir_fd=dir_fd)`, grava JSON canônico (`indent=2`, UTF-8), força `os.fchmod(fd, 0o600)` + `os.fsync(fd)`, substitui atomicamente com `os.replace(tmp_name, PROVIDER_VAULT_FILENAME, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)` e executa `os.fsync(dir_fd)`, removendo o temporário em caso de erro.
   - Em `test_provider`, a requisição HTTP executa **fora** de `self._lock`; ao persistir o veredito sob `self._lock`, verifica se a configuração do provedor (`updated_at`/presença) não mudou ou foi removida por `configure_provider`/`delete_provider` concorrente (caso tenha mudado enquanto o teste rodava, preserva a nova configuração sem sobrescrevê-la com resultado obsoleto).
   - Em plataformas sem `O_NOFOLLOW` / `O_DIRECTORY` (fallback não POSIX), executa validação equivalente via `os.lstat` (rejeitando symlinks) e `os.replace`.

### 3.3 Schema fechado de `ProviderStatus` (`additionalProperties: false`, **15 chaves**)

| Campo | Tipo JSON | Regra / Default quando `NOT_CONFIGURED` |
|---|---|---|
| `provider_id` | `string` | Um de `VALID_PROVIDER_IDS` |
| `label` | `string` | Rótulo fixo em pt-BR |
| `mode` | `string` | `'local'` ou `'cloud_free'` |
| `host` | `string` | `'127.0.0.1'`, `'openrouter.ai'` ou `'opencode.ai'` |
| `configured` | `boolean` | `false` antes de `configure_provider`; `true` quando salvo no cofre |
| `enabled` | `boolean` | `false` quando não configurado; booleano configurado quando `configured=true` |
| `auth_mode` | `string` | `'none'` (`local_discovery` / não configurado), `'public'` ou `'api_key'` |
| `has_secret` | `boolean` | `true` apenas se `auth_mode == 'api_key'` e segredo não vazio presente |
| `port` | `integer \| null` | Inteiro `1..65535` em `local_discovery` (`11434` quando não configurado ou omitido); `null` nos provedores cloud |
| `default_model` | `string \| null` | `string` validado (`MODEL_ID_RE`) ou `null` |
| `availability` | `string` | `'NOT_CONFIGURED'`, `'UNVERIFIED'`, `'AVAILABLE'` ou `'INDISPONÍVEL'` |
| `updated_at` | `string \| null` | Timestamp UTC RFC 3339 `Z` ou `null` |
| `last_tested_at` | `string \| null` | Timestamp UTC RFC 3339 `Z` do último `test_provider` ou `null` |
| `last_reason_code` | `string \| null` | Último `reason_code` de `test_provider` ou `null` |
| `last_verified_models_count` | `integer \| null` | `models_count` (`int`) do último `test_provider` ou `null` antes do 1º teste / após reconfiguração |

### 3.3b Schema fechado de `ProviderTestResponse` (`additionalProperties: false`, **8 chaves**)

| Campo | Tipo JSON | Regra determinística |
|---|---|---|
| `provider` | `ProviderStatus` | Estado atualizado do provedor (sem segredos) |
| `ok` | `boolean` | `true` somente quando `availability == 'AVAILABLE'` e `reason_code == 'PROVIDER_READY'` |
| `availability` | `string` | `'AVAILABLE'` quando `ok=True`; `'INDISPONÍVEL'` quando `ok=False` |
| `reason_code` | `string` | Um dos códigos fechados de teste na Seção 2.2 |
| `checked_model` | `string \| null` | `target_model = model if model is not None else entry.get('default_model')` (`null` quando nenhum dos dois existe) |
| `models_count` | `integer` | Contagem `>= 0` de modelos válidos/gratuitos verificados no catálogo (`200 OK`); `0` em pré-checagem ou falha HTTP/rede/JSON/eco |
| `sample_models` | `array[string]` | Lista ordenada e limitada a no máximo `50` IDs verificados do catálogo `200 OK`; `[]` quando não há catálogo válido |
| `explanation` | `ExplanationCard \| null` | `null` quando `ok=True`; cartão `ADR-025` quando `ok=False` (`category='POLICY_VIOLATION'` para `SECRET_ECHO_BLOCKED`, `'FUNCTIONAL_FAILURE'` nos demais casos) |

### 3.4 Métodos públicos e regras de validação por provedor

1. **`list_providers() -> list[dict]`:** valida cofre (se existir no disco) e devolve os 3 `ProviderStatus` em `VALID_PROVIDER_IDS`.
2. **`get_provider(provider_id: str) -> dict`:** rejeita `provider_id` desconhecido com `ProviderNotFoundError`; valida cofre e retorna `ProviderStatus`.
3. **`configure_provider(provider_id: str, config: Mapping[str, object]) -> dict`:**
   - Exige `provider_id` válido (`ProviderNotFoundError`) e `isinstance(config, Mapping)` (`CoreError`).
   - Em atualização parcial de provedor já configurado, omitir `'enabled'` ou `'default_model'` **preserva** os valores atuais armazenados (enviar `"default_model": null` limpa explicitamente para `None`). Na primeira configuração, os padrões são `enabled=True`, `default_model=None` e (`port=11434` em `local_discovery`).
   - **Chaves fechadas e validação por provedor (chaves extras ou tipos inválidos → `CoreError` `400`):**
     - `local_discovery`: chaves permitidas `{'port', 'default_model', 'enabled'}`. `port`: inteiro estrito (`type(v) is int`) em `1..65535` (padrão `11434` ou valor atual). `default_model`: `None` ou `MODEL_ID_RE` sem espaços (sem exigir sufixo `:free`/`-free`). `enabled`: booleano estrito. `auth_mode='none'`.
     - `openrouter_free`: chaves permitidas `{'api_key', 'default_model', 'enabled'}`. `api_key`: quando fornecido no JSON, **não pode** ser `None` nem inválido — exige string que case `SECRET_RE`; quando omitido em atualização de provedor já configurado com segredo existente, preserva o segredo atual; na primeira configuração (sem segredo salvo), `api_key` é obrigatório. `default_model`: `None` ou `MODEL_ID_RE` terminando em `':free'`. `enabled`: booleano estrito. `auth_mode='api_key'`.
     - `opencode_zen_free`: chaves permitidas `{'api_key', 'use_public_token', 'default_model', 'enabled'}`. `use_public_token`: booleano estrito quando fornecido. `api_key`: quando fornecido, exige string que case `SECRET_RE`. Proibido enviar `use_public_token=True` junto com `'api_key'` no mesmo payload (`CoreError`). Se `use_public_token is True`, define `auth_mode='public'` e remove eventual segredo pessoal armazenado. Se `use_public_token is False` sem enviar `api_key` e sem segredo pessoal pré-existente, falha fechado com `CoreError`. Na primeira configuração, exige `api_key` ou `use_public_token=True`. Em atualização parcial (ex.: alterando apenas `default_model` ou `enabled`), preserva o `auth_mode` e segredo atuais. `default_model`: `None` ou `MODEL_ID_RE` terminando em `'-free'`. `enabled`: booleano estrito.
   - Sempre grava `updated_at=now` e reinicia `availability='UNVERIFIED'`, `last_tested_at=None`, `last_reason_code=None`, `last_verified_models_count=None`.
4. **`delete_provider(provider_id: str) -> dict`:**
   - Exige `provider_id` válido (`ProviderNotFoundError`).
   - Se não houver cofre em disco, retorna `{'provider': <status NOT_CONFIGURED>, 'deleted': False}` **sem** criar diretório/arquivo.
   - Se o cofre existir, remove a entrada do provedor (inclusive o segredo) e grava atomicamente, retornando `{'provider': <status NOT_CONFIGURED>, 'deleted': bool}`.
5. **`secret_resolver(provider_id: str) -> Callable[[], str | None]`:**
   - Exige `provider_id in ('openrouter_free', 'opencode_zen_free')` (`CoreError` caso contrário).
   - O callable retornado re-lê o cofre com todas as garantias de integridade: retorna `None` se o provedor não estiver configurado ou estiver com `enabled=False`, `'public'` para `opencode_zen_free` em `auth_mode='public'`, ou a chave `api_key` em `auth_mode='api_key'`.
6. **`test_provider(provider_id: str, *, model: str | None = None, connection_factory: Callable[[], http.client.HTTPConnection] | None = None, timeout_seconds: float = DEFAULT_TEST_TIMEOUT_SECONDS) -> dict`:**
   - Exige `provider_id` válido (`ProviderNotFoundError`) e `timeout_seconds` numérico nativo (`int`/`float`, não `bool`/`NaN`/infinito) em `0.05..10.0`.
   - Se `model` for informado: exige string que respeite `MODEL_ID_RE`, além do sufixo `':free'` em `openrouter_free` e `'-free'` em `opencode_zen_free` (`local_discovery` valida apenas `MODEL_ID_RE`).
   - Calcula `target_model = model if model is not None else entry_default_model` (`None` se não configurado/omitido).
   - Se não configurado → não toca o disco e retorna `ProviderTestResponse` com `ok=False`, `availability='INDISPONÍVEL'`, `reason_code='PROVIDER_NOT_CONFIGURED'`, `checked_model=model`, `models_count=0`, `sample_models=[]`, `explanation` (`category='FUNCTIONAL_FAILURE'`).
   - Se `enabled=False` → persiste `availability='INDISPONÍVEL'`, `last_reason_code='PROVIDER_DISABLED'`, `last_verified_models_count=0` e retorna `ok=False`, `checked_model=target_model`, `models_count=0`, `sample_models=[]`, `explanation` (`category='FUNCTIONAL_FAILURE'`).
   - Caso contrário, executa consulta `GET` somente leitura ao endpoint oficial fixo do provedor (ou `connection_factory()` nos testes offline) usando `deadline = time.monotonic() + timeout_seconds` e `threading.Timer` para abortar a conexão ao expirar o prazo, com limite `MAX_PROVIDER_RESPONSE_BYTES`:
     - Fronteira determinística de falha de transporte: `TimeoutError`, `socket.timeout`, disparo do timer de timeout ou `time.monotonic() >= deadline` classificam como `PROVIDER_TIMEOUT`; demais falhas `OSError` / `ssl.SSLError` / `http.client.HTTPException` classificam como `PROVIDER_UNREACHABLE`.
     - `local_discovery`: `HTTPConnection('127.0.0.1', port, timeout=timeout_seconds)` em `GET /v1/models`. Exige resposta JSON `200` com lista `'data'` no formato OpenAI-compatible (`[{'id': str, ...}]`).
     - `openrouter_free`: `HTTPSConnection('openrouter.ai', timeout=timeout_seconds, context=...)` em `GET /api/v1/models` com `Authorization: Bearer <secret>`; verifica modelos `:free` com `pricing` contendo `prompt` e `completion` e todos os valores zero decimal.
     - `opencode_zen_free`: `HTTPSConnection('opencode.ai', timeout=timeout_seconds, context=...)` em `GET /zen/v1/models` com `Authorization: Bearer <secret>`; verifica modelos `-free` (com `pricing` zero decimal quando presente).
   - Varre resposta bruta e JSON serializado com `SecretWindowScanner` quando houver chave pessoal (`SECRET_ECHO_BLOCKED`, `category='POLICY_VIOLATION'`).
   - Se `target_model is not None` e não constar entre os modelos verificados do catálogo `200`, falha com `PROVIDER_MODEL_NOT_FREE_OR_MISSING` mantendo os `models_count` e `sample_models` (`<= 50`) extraídos do catálogo válido.
   - Persiste atomicamente no cofre (sob a proteção contra *lost update* da Seção 3.2) `availability` (`'AVAILABLE'` ou `'INDISPONÍVEL'`), `last_tested_at`, `last_reason_code` e `last_verified_models_count=models_count`, retornando `ProviderTestResponse` sem qualquer segredo.

---

## 4. Integração com `doctor` (`B1.5`), `GuidedWebServer` (`B1.7`) e OpenAPI 3.1

### 4.1 `udh/execution/doctor.py` e `udh/core/service.py`

- `run_doctor` e `CoreService.doctor` ganham os parâmetros opcionais *keyword-only* `provider_store: ProviderCredentialStore | None = None` e `credentials_dir: str | Path | None = None`.
- **Retrocompatibilidade garantida:** quando ambos são `None` e `'providers'` não está em `env_probes`, `run_doctor` mantém exatamente os mesmos checks anteriores (preservando [`tests/test_policy_v2_and_doctor.py`](../../../tests/test_policy_v2_and_doctor.py) e `checks_total == 6` em [`tests/test_web_api_hardening.py`](../../../tests/test_web_api_hardening.py)).
- **Precedência explícita em `run_doctor` (independente de outros probes):**
  1. Se `env_probes is not None and 'providers' in env_probes`: avalia o probe sintético `env_probes['providers']` (`{'vault_ok': bool, 'vault_error_code'?: str, 'providers'?: list[dict]}`) **com precedência**, mesmo que `provider_store`/`credentials_dir` também tenham sido passados.
  2. Senão, se `provider_store is not None` ou `credentials_dir is not None` (informar ambos simultaneamente lança `CoreError`): inspeciona diretamente o cofre real (`ProviderCredentialStore`) **mesmo quando `env_probes` está presente para plataforma/cgroups/podman** (como nos testes do `GuidedWebServer`), adicionando o check `id: 'providers'`:
     - `ProviderVaultError` ao inspecionar o cofre → `status: 'NOT_READY'`, `reason_code: 'PROVIDER_VAULT_INTEGRITY_FAILED'`, sem stacktrace/segredo vazado (`overall_status -> 'NOT_READY'`), com `details={'vault_ok': False, 'vault_reason_code': exc.reason_code, 'unavailable_providers': [], 'providers': []}`.
     - Se houver ao menos 1 provedor configurado + habilitado com `availability == 'INDISPONÍVEL'` → `status: 'LIMITED'`, `reason_code: 'PROVIDER_UNAVAILABLE'`, levando `overall_status` para no mínimo `'READY_WITH_LIMITS'`, sem relaxar `Policy v2`, com `details={'vault_ok': True, 'unavailable_providers': [...], 'providers': [<ProviderStatus>, ...]}`.
     - Caso contrário → `status: 'READY'`, `reason_code: 'PROVIDERS_READY'` (se ao menos 1 configurado e `enabled=True`) ou `'PROVIDERS_NONE_CONFIGURED'` (se nenhum configurado ou todos com `enabled=False`), com `details={'vault_ok': True, 'unavailable_providers': [], 'providers': [<ProviderStatus>, ...]}`.

### 4.2 `udh/web/server.py` (`GuidedWebServer` e rotas `/api/settings/providers*`)

- `GuidedWebServer.__init__` adiciona os parâmetros opcionais retrocompatíveis:
  - `provider_store: ProviderCredentialStore | None = None`
  - `credentials_dir: str | Path | None = None` *(informar `provider_store` e `credentials_dir` simultaneamente levanta `CoreError` fail-closed)*
  - `provider_connection_factories: Mapping[str, Callable[[], object]] | None = None` *(chaves validadas em `VALID_PROVIDER_IDS` e valores chamáveis, senão `CoreError`; `POST /api/settings/providers/{provider_id}/test` repassa `self.app.provider_connection_factories.get(provider_id)`)*
  - Padrão quando `provider_store is None`: `ProviderCredentialStore(credentials_dir if credentials_dir is not None else (self.trust_store.root / 'credentials'))`.
- **Respeito à retrocompatibilidade de `/api/overview`, `/api/doctor` e `/api/doctor/conformance`:**
  - `GET /api/doctor`: aceita query param opcional `include_providers` em `('true', 'false')` além de `include_db`. Quando omitido, passa `provider_store=self.app.provider_store` **somente se** `self.app.provider_store.has_vault_on_disk()` for `True` (senão `None`); `'true'` força inclusão; `'false'` omite.
  - `GET /api/overview` e `POST /api/doctor/conformance`: passam `provider_store=self.app.provider_store if self.app.provider_store.has_vault_on_disk() else None`.
- **Novas rotas HTTP (sob proteção integral `B1.7`: `Host`, `Origin`, `Sec-Fetch-Site`, `X-UDH-Token`, JSON sem chaves duplicadas/não finitos, query estrita, `_ui_security_headers()`):**

| Rota | Métodos | Query / Corpo permitido | Resposta de sucesso | Códigos de erro mapeados (incl. `B1.7`) |
|---|---|---|---|---|
| `/api/settings/providers` | `GET` | Query vazia | `200 OK` `{'providers': [<ProviderStatus>, ...], 'vault_status': 'READY'}` | `400`, `401`, `403` (`PROVIDER_VAULT_*`/origem), `405`, `409` (`PROVIDER_VAULT_*`), `421`, `503` |
| `/api/settings/providers/{provider_id}` | `PUT` | Path `^/api/settings/providers/([a-z0-9_-]{1,64})$`, query vazia, JSON objeto com chaves fechadas por provedor | `200 OK` `{'provider': <ProviderStatus>}` | `400` (`INVALID_JSON`, `CORE_CONTRACT_ERROR`), `401`, `403`, `404` (`PROVIDER_NOT_FOUND` ou `NOT_FOUND`), `405`, `409`, `413`, `421`, `503` |
| `/api/settings/providers/{provider_id}` | `DELETE` | Path `^/api/settings/providers/([a-z0-9_-]{1,64})$`, query vazia, corpo vazio ou `{}` (chaves extras → `400`) | `200 OK` `{'provider': <ProviderStatus>, 'deleted': bool}` | `400`, `401`, `403`, `404` (`PROVIDER_NOT_FOUND` ou `NOT_FOUND`), `405`, `409`, `413`, `421`, `503` |
| `/api/settings/providers/{provider_id}/test` | `POST` | Path `^/api/settings/providers/([a-z0-9_-]{1,64})/test$`, query vazia, corpo vazio ou `{}` ou `{'model': str}` (chaves extras ou `"model": null`/não-string → `400`) | `200 OK` `<ProviderTestResponse>` *(mesmo quando `ok=false`, pois o diagnóstico `INDISPONÍVEL` foi produzido sem erro de protocolo)* | `400`, `401`, `403`, `404` (`PROVIDER_NOT_FOUND` ou `NOT_FOUND`), `405`, `409`, `413`, `421`, `503` |

### 4.3 Atualização de `API_ROUTE_SPECS` e `contracts/udh-api.openapi.json`

- `API_ROUTE_SPECS` passa de 18 paths / 20 operações para **21 paths / 24 operações** (adicionando `/api/settings/providers` `GET`, `/api/settings/providers/{provider_id}` `PUT`/`DELETE`, `/api/settings/providers/{provider_id}/test` `POST`).
- Atualizar `contracts/udh-api.openapi.json`:
  - `info.version = "0.9.0-t3"`, `info.description` para `(Change 9 T1–T3)`.
  - Adicionar `components/parameters/ProviderIdPath` (`pattern: "^[a-z0-9_-]{1,64}$"`), query parameter opcional `include_providers` com `schema: {"type": "string", "enum": ["true", "false"]}` *(sem `default`, preservando autodetecção tri-estado igual a `include_db`)* em `GET /api/doctor`, descrição de `NotFound` incluindo `PROVIDER_NOT_FOUND` e respostas `400`/`401`/`403`/`404`/`405`/`409`/`413`/`421`/`503` (`ServiceUnavailable`) nas novas rotas.
  - Fechar os **10 novos schemas**:
    - `ProviderId` (`enum: ["local_discovery", "openrouter_free", "opencode_zen_free"]`)
    - `ProviderAvailability` (`enum: ["NOT_CONFIGURED", "UNVERIFIED", "AVAILABLE", "INDISPONÍVEL"]`)
    - `ProviderAuthMode` (`enum: ["none", "public", "api_key"]`)
    - `ProviderStatus` (`additionalProperties: false`, 15 campos obrigatórios da Seção 3.3)
    - `ProviderListResponse` (`required: ["providers", "vault_status"]`, `vault_status: {"type": "string", "enum": ["READY"]}`, `additionalProperties: false`)
    - `ConfigureProviderRequest` (`properties`: `port` `integer` `1..65535`, `default_model` `["string", "null"]`, `enabled` `boolean`, `api_key` `string` `minLength: 8`, `use_public_token` `boolean`; `additionalProperties: false`)
    - `ProviderResponse` (`required: ["provider"]`, `additionalProperties: false`)
    - `DeleteProviderResponse` (`required: ["provider", "deleted"]`, `additionalProperties: false`)
    - `TestProviderRequest` (`properties`: `model` `{"type": "string", "minLength": 1}` — rejeitando `null`; `additionalProperties: false`)
    - `ProviderTestResponse` (`additionalProperties: false`, 8 campos obrigatórios da Seção 3.3b).
  - Manter paridade exata verificada por [`tests/test_openapi_contract.py`](../../../tests/test_openapi_contract.py).

---

## 5. Critérios verificáveis e plano de testes (`C9-03`)

| Item | Comportamento observável (100% offline, sem credenciais reais) | Evidência esperada |
|---|---|---|
| `T3.1` | Segurança física do cofre: inicialização/listagem preguiçosa sem criar arquivos; escrita atômica `0700`/`0600`; rejeição fail-closed de `.git`, `forbidden_roots`, symlink no diretório ou no arquivo (`O_NOFOLLOW`), permissões inseguras (`0755`/`0644`), JSON corrompido/chaves duplicadas/`NaN` e tamanho `> 64 KiB`. | `tests/test_providers_and_credentials.py` |
| `T3.2` | Validação por provedor e redação `DEF-04`: `local_discovery` só loopback/rejeita `api_key`/valida `port`; `openrouter_free` exige `SECRET_RE` e `:free`, preserva segredo ao atualizar apenas `default_model`/`enabled`; `opencode_zen_free` trata `use_public_token` vs `api_key` e `-free`; qualquer alteração volta `availability` a `'UNVERIFIED'`; `DELETE` remove segredo de forma idempotente; nenhuma string de resposta/erro/status contém o segredo informado. | `tests/test_providers_and_credentials.py` |
| `T3.3` | Teste offline de provedores (`connection_factory` injetável): `AVAILABLE` em resposta `200` válida com modelo gratuito/loopback; `INDISPONÍVEL` determinístico para `PROVIDER_NOT_CONFIGURED`, `PROVIDER_DISABLED`, `PROVIDER_AUTH_FAILED` (`401`/`403`), `PROVIDER_HTTP_ERROR` (`500`), `PROVIDER_UNREACHABLE`, `PROVIDER_TIMEOUT`, `PROVIDER_INVALID_RESPONSE`, `PROVIDER_RESPONSE_TOO_LARGE` (`> 4 MiB`), `PROVIDER_NO_FREE_MODELS`, `PROVIDER_MODEL_NOT_FREE_OR_MISSING` (modelo pago/inexistente) e `SECRET_ECHO_BLOCKED`. | `tests/test_providers_and_credentials.py` |
| `T3.4` | Integração real offline com `InferenceGateway`: `secret_resolver` fornece segredo válido em execução para `openrouter_free` e `opencode_zen_free` (`public` e chave pessoal); desabilitar ou remover o provedor faz `InferenceGateway.start()` falhar fechado; `local_discovery` usa `port` configurado. | `tests/test_providers_and_credentials.py` |
| `T3.5` | Integração `doctor` (`B1.5`) sem alterar `Policy v2`: sem cofre no disco `checks_total == 6` preservado; com cofre, provedor `INDISPONÍVEL` marca check `providers` como `LIMITED` (`READY_WITH_LIMITS`) e cofre adulterado (symlink/permissão) marca `NOT_READY` (`PROVIDER_VAULT_INTEGRITY_FAILED`), mantendo `policy_v2_sha256()` intacto. | `tests/test_providers_and_credentials.py` |
| `T3.6` | Rotas HTTP `/api/settings/providers*`, segurança `B1.7` (`401`/`403`/`421`/`405`/JSON duplicado), `404 PROVIDER_NOT_FOUND` para provedores não suportados (ex.: `openai`) e paridade OpenAPI **21 paths / 24 operações** com validação de respostas ao vivo. | `tests/test_providers_and_credentials.py`, `tests/test_openapi_contract.py` |

---

## 6. Sequência de verificação ao implementar T3 (após aprovação)

1. Confirmar preservação integral dos arquivos protegidos (`udh/core/policy.py`, `udh/core/domain.py`, `udh/execution/gateway.py`, `bootstrap/slice1/**`, `runtime/*.json`, etc.).
2. Executar guarda estrutural (`PYTHONDONTWRITEBYTECODE=1 python3 scripts/dev.py structure`) e suíte focada (`tests.test_providers_and_credentials`, `tests.test_openapi_contract`, `tests.test_web_api_hardening`, `tests.test_policy_v2_and_doctor`, `tests.test_runtime_and_gateway`).
3. Executar a suíte complementar completa com `0` skips (`TMPDIR=/tmp PYTHONDONTWRITEBYTECODE=1 UDH_TEST_OPENSPEC=... UDH_TEST_DISCOVERY_PI=1 python3 scripts/dev.py test`).
4. Submeter o candidato isolado de código/contrato/teste a revisão independente R2/F-02 (`PASS`).
5. Sincronizar todos os documentos ativos (`STATE.md`, `MEMORY.md`, `README.md`, `AGENTS.md`, `openspec/project.md`, `docs/architecture/REPO-STRUCTURE.md`, `proposal.md`, `tasks.md` e este delta), respeitando os tetos estritos de linhas/palavras.
