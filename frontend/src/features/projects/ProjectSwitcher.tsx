import { useCallback, useEffect, useId, useState } from "react"
import { AlertTriangle, Check, FolderKanban, Plus } from "lucide-react"

import { ApiError, createRequestId, record } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import type { ProjectRecord, ProjectsListResponse } from "@/api/types"
import { Button } from "@/components/ui/button"
import { ModalDialog, StateBadge } from "@/components/udh/shared"

const CAPABILITY_LABELS: ReadonlyArray<
  [keyof ProjectRecord["capabilities"], string]
> = [
  ["has_workspace", "Workspace"],
  ["has_git_dir", "Git"],
  ["has_docs_root", "Docs"],
  ["has_protected_data_root", "Dados protegidos"],
  ["has_exports_root", "Exportações"],
  ["discovery_enabled", "Descoberta"],
]

function isProjectsListResponse(value: unknown): value is ProjectsListResponse {
  if (!record(value)) return false
  if (typeof value.multi_project_enabled !== "boolean") return false
  if (typeof value.active_project_id !== "string") return false
  if (!Array.isArray(value.projects)) return false
  if (typeof value.total !== "number") return false
  return true
}

function formatProjectError(err: unknown, redact: (text: string) => string) {
  if (err instanceof ApiError) {
    if (err.reasonCode === "PROJECT_SWITCH_BUSY") {
      return "Há uma operação ativa no projeto atual. Aguarde a conclusão ou encerre o preview/app antes de trocar. O projeto atual foi mantido."
    }
    if (err.reasonCode === "PROJECT_SWITCH_IN_PROGRESS") {
      return "Outra troca de projeto já está em andamento. Aguarde um instante e tente novamente. O projeto atual foi mantido."
    }
    if (err.reasonCode === "PROJECT_NAME_CONFLICT") {
      return "Já existe um projeto com este nome. Escolha um nome diferente."
    }
    if (err.reasonCode === "PROJECT_LIMIT_EXCEEDED") {
      return "O limite máximo de projetos deste diretório foi atingido."
    }
    return redact(
      err.explanation.what_happened ?? err.message ?? "Falha na operação."
    )
  }
  return redact("Não foi possível concluir a operação de projeto.")
}

export function ProjectSwitcher({
  api,
  uiMode,
  onProjectSwitched,
}: {
  api: UdhApi
  uiMode: "guided" | "engineering"
  onProjectSwitched: (nextProjectId: string) => void
}) {
  const [state, setState] = useState<ProjectsListResponse | null>(null)
  const [switcherOpen, setSwitcherOpen] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null)
  const [createError, setCreateError] = useState<string | null>(null)
  const [newName, setNewName] = useState("")
  const [newDescription, setNewDescription] = useState("")
  const [createReqId, setCreateReqId] = useState(() =>
    createRequestId("project")
  )
  const nameInputId = useId()
  const descInputId = useId()

  const loadProjects = useCallback(
    async (signal?: AbortSignal, options?: { preserveOnError?: boolean }) => {
      try {
        const res = await api.projects.list(signal)
        if (signal?.aborted) return
        if (isProjectsListResponse(res)) {
          setState(res)
        } else if (!options?.preserveOnError) {
          setState(null)
        }
      } catch {
        if (!signal?.aborted && !options?.preserveOnError) {
          setState(null)
        }
      }
    },
    [api]
  )

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    api.projects
      .list(controller.signal)
      .then((res) => {
        if (!active || controller.signal.aborted) return
        setState(isProjectsListResponse(res) ? res : null)
      })
      .catch(() => {
        if (active && !controller.signal.aborted) {
          setState(null)
        }
      })
    return () => {
      active = false
      controller.abort()
    }
  }, [api])

  const activeProject =
    state?.projects.find((p) => p.project_id === state.active_project_id) ??
    state?.projects.find((p) => p.active) ??
    null

  if (!state || !state.multi_project_enabled) {
    return (
      <span
        aria-label="Projeto ativo"
        className="inline-flex max-w-[130px] items-center gap-1 rounded-full border bg-muted/40 px-2 py-0.5 text-[11px] font-medium text-muted-foreground sm:max-w-[180px]"
      >
        <FolderKanban className="size-3 shrink-0" aria-hidden="true" />
        <span className="truncate">
          {activeProject?.name ?? "Projeto padrão"}
        </span>
      </span>
    )
  }

  async function handleSelect(projectId: string) {
    if (busyId !== null) return
    setBusyId(projectId)
    setErrorMsg(null)
    setNoticeMsg(null)
    try {
      const res = await api.projects.select(projectId)
      if (res.switched) {
        setState((prev) =>
          prev
            ? {
                ...prev,
                active_project_id: res.active_project_id,
                projects: prev.projects.map((p) => ({
                  ...p,
                  active: p.project_id === res.active_project_id,
                })),
              }
            : prev
        )
        await loadProjects(undefined, { preserveOnError: true })
        setSwitcherOpen(false)
        onProjectSwitched(res.active_project_id)
      } else {
        await loadProjects(undefined, { preserveOnError: true })
        setNoticeMsg("Este projeto já está ativo.")
      }
    } catch (err) {
      setErrorMsg(formatProjectError(err, api.client.redact))
    } finally {
      setBusyId(null)
    }
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault()
    if (creating) return
    const cleanName = newName.trim()
    if (!cleanName) {
      setCreateError("Informe um nome para o novo projeto.")
      return
    }
    setCreating(true)
    setCreateError(null)
    try {
      const res = await api.projects.create({
        name: cleanName,
        description: newDescription.trim(),
        request_id: createReqId,
      })
      await loadProjects()
      setCreateOpen(false)
      setNewName("")
      setNewDescription("")
      setCreateReqId(createRequestId("project"))
      setNoticeMsg(
        `Projeto "${res.project.name}" criado. Clique em "Selecionar" quando quiser trocar para ele.`
      )
      setErrorMsg(null)
    } catch (err) {
      setCreateError(formatProjectError(err, api.client.redact))
    } finally {
      setCreating(false)
    }
  }

  return (
    <>
      <Button
        type="button"
        size="sm"
        variant="outline"
        aria-label="Alternar projeto"
        aria-haspopup="dialog"
        aria-expanded={switcherOpen}
        onClick={() => {
          setErrorMsg(null)
          setNoticeMsg(null)
          setSwitcherOpen(true)
          void loadProjects()
        }}
        className="max-w-[110px] gap-1.5 px-2 sm:max-w-[190px] sm:px-3"
      >
        <FolderKanban className="size-3.5 shrink-0" aria-hidden="true" />
        <span className="truncate">
          {activeProject?.name ?? "Projeto inicial"}
        </span>
      </Button>

      <ModalDialog
        open={switcherOpen}
        title="Projetos e workspaces"
        onClose={() => setSwitcherOpen(false)}
        wide
      >
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-muted-foreground">
              Cada projeto mantém banco, TrustStore e workspace isolados.
            </p>
            <Button
              type="button"
              size="sm"
              onClick={() => {
                setCreateError(null)
                setNewName("")
                setNewDescription("")
                setCreateReqId(createRequestId("project"))
                setCreateOpen(true)
              }}
            >
              <Plus aria-hidden="true" />
              Novo projeto
            </Button>
          </div>

          {errorMsg && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
            >
              <AlertTriangle
                className="mt-0.5 size-4 shrink-0"
                aria-hidden="true"
              />
              <span className="wrap-break-word">{errorMsg}</span>
            </div>
          )}

          {noticeMsg && (
            <div
              role="status"
              className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-3 text-xs text-emerald-800 dark:text-emerald-200"
            >
              {noticeMsg}
            </div>
          )}

          <ul className="space-y-2" aria-label="Lista de projetos">
            {state.projects.map((proj) => {
              const isActive = proj.project_id === state.active_project_id
              return (
                <li
                  key={proj.project_id}
                  className="flex flex-col gap-2 rounded-xl border bg-card p-3 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium wrap-break-word">
                        {proj.name}
                      </span>
                      {isActive && <StateBadge value="ACTIVE" label="Ativo" />}
                      {uiMode === "engineering" &&
                        proj.schema_version !== null && (
                          <StateBadge
                            value="NEUTRAL"
                            label={`v${proj.schema_version}`}
                          />
                        )}
                    </div>
                    {proj.description && (
                      <p className="text-xs wrap-break-word text-muted-foreground">
                        {proj.description}
                      </p>
                    )}
                    {uiMode === "engineering" && (
                      <div className="space-y-1 pt-1">
                        <p className="font-mono text-[11px] break-all text-muted-foreground">
                          {proj.project_id}
                        </p>
                        <div className="flex flex-wrap gap-1">
                          {CAPABILITY_LABELS.map(([key, label]) => (
                            <span
                              key={key}
                              className="rounded border bg-muted/40 px-1.5 py-0.5 text-[10px] text-muted-foreground"
                            >
                              {label}: {proj.capabilities[key] ? "sim" : "não"}
                            </span>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>

                  <div className="shrink-0">
                    {isActive ? (
                      <span className="inline-flex items-center gap-1 text-xs font-medium text-emerald-700 dark:text-emerald-300">
                        <Check className="size-3.5" aria-hidden="true" />
                        Selecionado
                      </span>
                    ) : (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={busyId !== null}
                        onClick={() => void handleSelect(proj.project_id)}
                      >
                        {busyId === proj.project_id
                          ? "Trocando…"
                          : "Selecionar"}
                      </Button>
                    )}
                  </div>
                </li>
              )
            })}
          </ul>
        </div>
      </ModalDialog>

      <ModalDialog
        open={createOpen}
        title="Novo projeto"
        onClose={() => {
          if (!creating) setCreateOpen(false)
        }}
      >
        <form className="space-y-4" onSubmit={(e) => void handleCreate(e)}>
          <div className="space-y-1.5">
            <label htmlFor={nameInputId} className="text-sm font-medium">
              Nome do projeto
            </label>
            <input
              id={nameInputId}
              type="text"
              required
              maxLength={80}
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Ex.: Controle de tarefas"
              className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor={descInputId} className="text-sm font-medium">
              Descrição (opcional)
            </label>
            <textarea
              id={descInputId}
              rows={3}
              maxLength={280}
              value={newDescription}
              onChange={(e) => setNewDescription(e.target.value)}
              placeholder="Resumo curto do objetivo deste projeto."
              className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
            />
          </div>

          {createError && (
            <p role="alert" className="text-xs text-destructive">
              {createError}
            </p>
          )}

          <p className="text-xs text-muted-foreground">
            Criar um projeto não altera automaticamente o projeto ativo atual.
          </p>

          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="ghost"
              disabled={creating}
              onClick={() => setCreateOpen(false)}
            >
              Cancelar
            </Button>
            <Button type="submit" disabled={creating}>
              {creating ? "Criando…" : "Criar projeto"}
            </Button>
          </div>
        </form>
      </ModalDialog>
    </>
  )
}
