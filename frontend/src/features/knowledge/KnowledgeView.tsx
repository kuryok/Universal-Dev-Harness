import { useCallback, useEffect, useRef, useState } from "react"
import { BookOpen, FileText, RefreshCw, Sparkles } from "lucide-react"

import { ApiError } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import type { DocQuery } from "@/api/endpoints/knowledge"
import type {
  DocCatalogEntry,
  DocExcerpt,
  SkillCatalogEntry,
} from "@/api/types"
import { Button } from "@/components/ui/button"
import { ReadError, StateBadge, UntrustedNotice } from "@/components/udh/shared"

function isPdfEntry(relPath: string, entry?: DocCatalogEntry | null): boolean {
  return (
    entry?.media_type === "application/pdf" ||
    relPath.toLowerCase().endsWith(".pdf")
  )
}

function isMarkdownEntry(
  relPath: string,
  entry?: DocCatalogEntry | null
): boolean {
  const lower = relPath.toLowerCase()
  return (
    entry?.media_type === "text/markdown" ||
    lower.endsWith(".md") ||
    lower.endsWith(".markdown")
  )
}

function parseOptionalPositiveInt(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed || !/^\d+$/.test(trimmed)) return null
  const num = Number(trimmed)
  if (!Number.isSafeInteger(num) || num < 1) return null
  return num
}

function buildDocReadQuery(
  relPath: string,
  entry: DocCatalogEntry | undefined,
  options: {
    lineStart: number
    lineEnd: number
    pageStart: string
    pageEnd: string
    section: string
  }
): DocQuery {
  if (isPdfEntry(relPath, entry)) {
    const pStart = parseOptionalPositiveInt(options.pageStart)
    const pEnd = parseOptionalPositiveInt(options.pageEnd)
    return {
      rel_path: relPath,
      ...(pStart !== null ? { page_start: pStart } : {}),
      ...(pEnd !== null ? { page_end: pEnd } : {}),
    }
  }

  const trimmedSection = options.section.trim()
  if (trimmedSection && isMarkdownEntry(relPath, entry)) {
    return {
      rel_path: relPath,
      section: trimmedSection,
    }
  }

  const safeStart = Math.max(1, Math.trunc(options.lineStart) || 1)
  const safeEnd = Math.max(safeStart, Math.trunc(options.lineEnd) || 120)
  return {
    rel_path: relPath,
    line_start: safeStart,
    line_end: safeEnd,
  }
}

function formatExcerptRange(item: DocExcerpt): string {
  if (item.media_type === "application/pdf" || item.total_pages != null) {
    const start = item.page_start ?? 1
    const end = item.page_end ?? item.total_pages ?? start
    const total = item.total_pages ?? end
    return `Páginas ${start}–${end} de ${total}${item.truncated ? " (trecho truncado)" : ""}`
  }
  const start = item.line_start ?? 1
  const end = item.line_end ?? 0
  const total = item.total_lines ?? 0
  const sec = item.section ? ` · seção: ${item.section}` : ""
  return `Linhas ${start}–${end} de ${total}${sec}${item.truncated ? " (trecho truncado)" : ""}`
}

export function KnowledgeView({
  api,
  uiMode = "engineering",
}: {
  api: UdhApi
  uiMode?: "guided" | "engineering"
}) {
  const [subView, setSubView] = useState<"docs" | "skills">("docs")
  const [docs, setDocs] = useState<DocCatalogEntry[]>([])
  const [selectedDoc, setSelectedDoc] = useState<string | null>(null)
  const [batchSelection, setBatchSelection] = useState<string[]>([])
  const [batchResult, setBatchResult] = useState<{
    excerpts?: DocExcerpt[]
    total_chars?: number
  } | null>(null)
  const [lineStart, setLineStart] = useState(1)
  const [lineEnd, setLineEnd] = useState(120)
  const [pageStart, setPageStart] = useState("")
  const [pageEnd, setPageEnd] = useState("")
  const [section, setSection] = useState("")
  const [excerpt, setExcerpt] = useState<DocExcerpt | null>(null)
  const [reading, setReading] = useState(false)

  const [phase, setPhase] = useState<"DISCOVER" | "SPEC" | "PLAN" | "REVIEW">(
    "DISCOVER"
  )
  const [stackProfile, setStackProfile] = useState("")
  const [skills, setSkills] = useState<SkillCatalogEntry[]>([])
  const [loadedSkill, setLoadedSkill] = useState<{
    skill_id: string
    relative_path: string
    sha256: string
    text: string
    references?: Array<{
      relative_path: string
      sha256: string
      text: string
    }>
  } | null>(null)
  const [error, setError] = useState<ApiError | null>(null)

  const readAbortRef = useRef<AbortController | null>(null)
  const skillAbortRef = useRef<AbortController | null>(null)

  const loadDocs = useCallback(
    async (signal?: AbortSignal) => {
      setError(null)
      try {
        const res = await api.knowledge.listDocs(signal)
        if (!signal?.aborted) setDocs(res.docs)
      } catch (err) {
        if (signal?.aborted || (err instanceof ApiError && err.isAbort)) return
        setError(err instanceof ApiError ? err : new ApiError(null))
      }
    },
    [api]
  )

  const loadSkills = useCallback(
    async (signal?: AbortSignal) => {
      setError(null)
      try {
        const res = await api.knowledge.listSkills(
          phase,
          stackProfile || undefined,
          signal
        )
        if (!signal?.aborted) setSkills(res.skills)
      } catch (err) {
        if (signal?.aborted || (err instanceof ApiError && err.isAbort)) return
        setError(err instanceof ApiError ? err : new ApiError(null))
      }
    },
    [api, phase, stackProfile]
  )

  useEffect(() => {
    const controller = new AbortController()
    if (subView === "docs") {
      void api.knowledge.listDocs(controller.signal).then(
        (res) => {
          if (!controller.signal.aborted) {
            setDocs(res.docs)
            setError(null)
          }
        },
        (err: unknown) => {
          if (
            !controller.signal.aborted &&
            !(err instanceof ApiError && err.isAbort)
          ) {
            setError(err instanceof ApiError ? err : new ApiError(null))
          }
        }
      )
    } else {
      void api.knowledge
        .listSkills(phase, stackProfile || undefined, controller.signal)
        .then(
          (res) => {
            if (!controller.signal.aborted) {
              setSkills(res.skills)
              setError(null)
            }
          },
          (err: unknown) => {
            if (
              !controller.signal.aborted &&
              !(err instanceof ApiError && err.isAbort)
            ) {
              setError(err instanceof ApiError ? err : new ApiError(null))
            }
          }
        )
    }
    return () => {
      controller.abort()
    }
  }, [api, subView, phase, stackProfile])

  useEffect(() => {
    return () => {
      readAbortRef.current?.abort()
      skillAbortRef.current?.abort()
    }
  }, [])

  const selectedDocEntry = selectedDoc
    ? docs.find((d) => d.relative_path === selectedDoc)
    : undefined
  const selectedIsPdf = selectedDoc
    ? isPdfEntry(selectedDoc, selectedDocEntry)
    : false
  const selectedIsMarkdown = selectedDoc
    ? isMarkdownEntry(selectedDoc, selectedDocEntry)
    : true

  async function readDoc(relPath: string) {
    readAbortRef.current?.abort()
    const controller = new AbortController()
    readAbortRef.current = controller

    setError(null)
    setReading(true)
    try {
      const entry = docs.find((d) => d.relative_path === relPath)
      const query = buildDocReadQuery(relPath, entry, {
        lineStart,
        lineEnd,
        pageStart,
        pageEnd,
        section,
      })
      const res = await api.knowledge.readDoc(query, controller.signal)
      if (controller.signal.aborted) return
      setSelectedDoc(relPath)
      setExcerpt(res.excerpt)
    } catch (err) {
      if (
        controller.signal.aborted ||
        (err instanceof ApiError && err.isAbort)
      ) {
        return
      }
      setError(err instanceof ApiError ? err : new ApiError(null))
    } finally {
      if (readAbortRef.current === controller) {
        setReading(false)
      }
    }
  }

  async function readBatch() {
    if (batchSelection.length === 0) return
    readAbortRef.current?.abort()
    const controller = new AbortController()
    readAbortRef.current = controller

    setError(null)
    setReading(true)
    try {
      const queries: DocQuery[] = batchSelection.map((relPath) => {
        const entry = docs.find((d) => d.relative_path === relPath)
        if (isPdfEntry(relPath, entry)) {
          const pStart = parseOptionalPositiveInt(pageStart)
          const pEnd = parseOptionalPositiveInt(pageEnd)
          return {
            rel_path: relPath,
            ...(pStart !== null ? { page_start: pStart } : {}),
            ...(pEnd !== null ? { page_end: pEnd } : {}),
          }
        }
        const safeStart = Math.max(1, Math.trunc(lineStart) || 1)
        const safeEnd = Math.max(safeStart, Math.trunc(lineEnd) || 60)
        return {
          rel_path: relPath,
          line_start: safeStart,
          line_end: safeEnd,
        }
      })
      const res = await api.knowledge.readDocsBatch(queries, controller.signal)
      if (controller.signal.aborted) return
      setBatchResult(res as { excerpts?: DocExcerpt[]; total_chars?: number })
    } catch (err) {
      if (
        controller.signal.aborted ||
        (err instanceof ApiError && err.isAbort)
      ) {
        return
      }
      setError(err instanceof ApiError ? err : new ApiError(null))
    } finally {
      if (readAbortRef.current === controller) {
        setReading(false)
      }
    }
  }

  function handleLoadSkill(skillId: string) {
    skillAbortRef.current?.abort()
    const controller = new AbortController()
    skillAbortRef.current = controller
    setError(null)
    void api.knowledge
      .getSkill(skillId, phase, stackProfile || undefined, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setLoadedSkill(res.skill)
      })
      .catch((err) => {
        if (
          controller.signal.aborted ||
          (err instanceof ApiError && err.isAbort)
        ) {
          return
        }
        setError(err instanceof ApiError ? err : new ApiError(null))
      })
  }

  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card p-4">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold">
            Documentos &amp; Skills Autorizadas
          </h2>
          <p className="text-xs text-muted-foreground">
            {uiMode === "guided"
              ? "Consulte documentos de referência (Markdown, texto ou PDF) e guias aprovados para o projeto."
              : "Leitura sob demanda de docs/ (MD/TXT/PDF) e catálogo verificado por SHA-256."}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant={subView === "docs" ? "default" : "outline"}
            onClick={() => setSubView("docs")}
          >
            <BookOpen />
            Docs ({docs.length})
          </Button>
          <Button
            type="button"
            size="sm"
            variant={subView === "skills" ? "default" : "outline"}
            onClick={() => setSubView("skills")}
          >
            <Sparkles />
            Skills
          </Button>
        </div>
      </div>

      <UntrustedNotice />

      {error && (
        <ReadError
          error={error}
          onRetry={() =>
            subView === "docs" ? void loadDocs() : void loadSkills()
          }
        />
      )}

      {subView === "docs" && (
        <div className="grid gap-4 lg:grid-cols-12">
          <section className="min-w-0 rounded-xl border bg-card p-4 lg:col-span-5">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold">Catálogo docs/</h3>
              <div className="flex items-center gap-1.5">
                {batchSelection.length > 0 && (
                  <Button
                    type="button"
                    size="xs"
                    variant="secondary"
                    disabled={reading}
                    onClick={() => void readBatch()}
                  >
                    Ler lote ({batchSelection.length})
                  </Button>
                )}
                <Button
                  type="button"
                  size="icon-sm"
                  variant="ghost"
                  aria-label="Atualizar documentos"
                  onClick={() => void loadDocs()}
                >
                  <RefreshCw className="size-3.5" />
                </Button>
              </div>
            </div>
            {docs.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                {uiMode === "guided"
                  ? "Nenhum documento de referência encontrado na pasta de documentação do projeto."
                  : "Nenhum documento listado (verifique --docs-root)."}
              </p>
            ) : (
              <ul className="space-y-1.5">
                {docs.map((d) => {
                  const checked = batchSelection.includes(d.relative_path)
                  return (
                    <li
                      key={d.relative_path}
                      className="flex min-w-0 items-center gap-1.5"
                    >
                      <input
                        type="checkbox"
                        aria-label={`Selecionar ${d.relative_path} para leitura em lote`}
                        disabled={d.supported === false}
                        checked={checked}
                        onChange={(e) => {
                          setBatchSelection((prev) =>
                            e.target.checked
                              ? [...prev, d.relative_path]
                              : prev.filter((item) => item !== d.relative_path)
                          )
                        }}
                      />
                      <Button
                        type="button"
                        variant="outline"
                        disabled={d.supported === false || reading}
                        aria-pressed={selectedDoc === d.relative_path}
                        className="h-auto min-w-0 flex-1 justify-between gap-2 px-3 py-2 text-left text-xs whitespace-normal aria-pressed:border-primary"
                        onClick={() => void readDoc(d.relative_path)}
                      >
                        <span className="flex min-w-0 items-center gap-1.5 break-all">
                          <FileText className="size-3.5 shrink-0" />
                          <span className="min-w-0">{d.relative_path}</span>
                          {d.supported === false && d.reason_code && (
                            <span className="text-[11px] text-muted-foreground">
                              ({d.reason_code})
                            </span>
                          )}
                        </span>
                        {d.size_bytes !== undefined && (
                          <span className="shrink-0 text-muted-foreground">
                            {Math.ceil(d.size_bytes / 1024)} KB
                          </span>
                        )}
                      </Button>
                    </li>
                  )
                })}
              </ul>
            )}
          </section>

          <section className="min-w-0 space-y-3 rounded-xl border bg-card p-4 lg:col-span-7">
            <h3 className="text-sm font-semibold break-all">
              Leitor sob demanda {selectedDoc ? `· ${selectedDoc}` : ""}
            </h3>
            <div className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2 xl:grid-cols-5">
              <label className="grid min-w-0 gap-1">
                <span>Linha inicial</span>
                <input
                  type="number"
                  min={1}
                  disabled={selectedIsPdf || Boolean(section.trim())}
                  value={lineStart}
                  onChange={(e) => setLineStart(Number(e.target.value) || 1)}
                  className="w-full min-w-0 rounded border border-input bg-background px-2 py-1 text-base disabled:opacity-50 sm:text-xs"
                />
              </label>
              <label className="grid min-w-0 gap-1">
                <span>Linha final</span>
                <input
                  type="number"
                  min={1}
                  disabled={selectedIsPdf || Boolean(section.trim())}
                  value={lineEnd}
                  onChange={(e) => setLineEnd(Number(e.target.value) || 120)}
                  className="w-full min-w-0 rounded border border-input bg-background px-2 py-1 text-base disabled:opacity-50 sm:text-xs"
                />
              </label>
              <label className="grid min-w-0 gap-1">
                <span>Pág. inicial (PDF)</span>
                <input
                  type="number"
                  min={1}
                  placeholder="opc."
                  disabled={Boolean(selectedDoc) && !selectedIsPdf}
                  value={pageStart}
                  onChange={(e) => setPageStart(e.target.value)}
                  className="w-full min-w-0 rounded border border-input bg-background px-2 py-1 text-base disabled:opacity-50 sm:text-xs"
                />
              </label>
              <label className="grid min-w-0 gap-1">
                <span>Pág. final (PDF)</span>
                <input
                  type="number"
                  min={1}
                  placeholder="opc."
                  disabled={Boolean(selectedDoc) && !selectedIsPdf}
                  value={pageEnd}
                  onChange={(e) => setPageEnd(e.target.value)}
                  className="w-full min-w-0 rounded border border-input bg-background px-2 py-1 text-base disabled:opacity-50 sm:text-xs"
                />
              </label>
              <label className="grid min-w-0 gap-1 sm:col-span-2 xl:col-span-1">
                <span>Seção (opcional)</span>
                <input
                  disabled={selectedIsPdf || !selectedIsMarkdown}
                  value={section}
                  onChange={(e) => setSection(e.target.value)}
                  placeholder="Título MD"
                  className="w-full min-w-0 rounded border border-input bg-background px-2 py-1 text-base disabled:opacity-50 sm:text-xs"
                />
              </label>
            </div>
            {selectedIsPdf && (
              <p className="text-[11px] text-muted-foreground">
                Documento PDF selecionado: apenas páginas opcionais são
                enviadas; seletores de linhas e seção são omitidos
                automaticamente.
              </p>
            )}
            {!selectedIsPdf && section.trim() && (
              <p className="text-[11px] text-muted-foreground">
                Seção Markdown preenchida: intervalo de linhas será omitido na
                consulta.
              </p>
            )}
            {selectedDoc && (
              <Button
                type="button"
                size="xs"
                disabled={reading}
                onClick={() => void readDoc(selectedDoc)}
              >
                Recarregar trecho
              </Button>
            )}
            {excerpt ? (
              <div className="min-w-0 space-y-2">
                <p className="text-[11px] text-muted-foreground">
                  {formatExcerptRange(excerpt)}
                </p>
                <pre className="max-h-96 overflow-x-auto overflow-y-auto rounded-lg border bg-muted/30 p-3 text-xs wrap-break-word whitespace-pre-wrap">
                  {excerpt.content}
                </pre>
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">
                Selecione um arquivo na lista para ler o trecho.
              </p>
            )}
            {batchResult?.excerpts && batchResult.excerpts.length > 0 && (
              <div className="min-w-0 space-y-2 border-t pt-3">
                <p className="text-xs font-semibold">
                  Leitura em lote ({batchResult.excerpts.length} trechos ·{" "}
                  {batchResult.total_chars ?? 0} caracteres)
                </p>
                {batchResult.excerpts.map((item, idx) => (
                  <div
                    key={`${item.relative_path}-${idx}`}
                    className="min-w-0 space-y-1 rounded-lg border bg-muted/20 p-2 text-xs"
                  >
                    <p className="font-medium break-all">
                      {item.relative_path}
                    </p>
                    <p className="text-[11px] text-muted-foreground">
                      {formatExcerptRange(item)}
                    </p>
                    <pre className="max-h-40 overflow-x-auto overflow-y-auto wrap-break-word whitespace-pre-wrap">
                      {item.content}
                    </pre>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      )}

      {subView === "skills" && (
        <div className="min-w-0 space-y-4">
          <div className="flex flex-wrap items-center gap-2 rounded-xl border bg-card p-4 text-xs">
            <span className="font-medium">Fase:</span>
            {(["DISCOVER", "SPEC", "PLAN", "REVIEW"] as const).map((p) => (
              <Button
                key={p}
                type="button"
                size="xs"
                variant={phase === p ? "default" : "outline"}
                onClick={() => setPhase(p)}
              >
                {p}
              </Button>
            ))}
            <label className="ml-auto flex items-center gap-1.5">
              <span>Stack:</span>
              <select
                aria-label="Filtrar stack de skill"
                value={stackProfile}
                onChange={(e) => setStackProfile(e.target.value)}
                className="rounded border bg-background px-1.5 py-1 text-xs"
              >
                <option value="">Todas</option>
                <option value="python3-stdlib-web-v1">
                  python3-stdlib-web-v1
                </option>
                <option value="python3-wheels-web-v1">
                  python3-wheels-web-v1
                </option>
              </select>
            </label>
          </div>

          <div className="grid gap-3 md:grid-cols-2">
            {skills.map((s) => (
              <div
                key={s.skill_id}
                className="flex min-w-0 flex-col justify-between gap-2 rounded-xl border bg-card p-4 text-xs"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="font-semibold break-all">{s.skill_id}</p>
                    <StateBadge value={s.phases.join(", ")} />
                  </div>
                  <p className="mt-1 break-all text-muted-foreground">
                    <code>{s.relative_path}</code>
                  </p>
                  {uiMode === "engineering" && (
                    <p className="text-[11px] break-all text-muted-foreground">
                      SHA-256: <code>{s.sha256.slice(0, 16)}…</code>
                    </p>
                  )}
                </div>
                <Button
                  type="button"
                  size="xs"
                  variant="outline"
                  onClick={() => handleLoadSkill(s.skill_id)}
                >
                  Ler skill
                </Button>
              </div>
            ))}
          </div>

          {loadedSkill && (
            <div className="min-w-0 space-y-3 rounded-xl border bg-card p-4 text-xs">
              <p className="font-semibold break-all">
                {loadedSkill.skill_id} ·{" "}
                <code>{loadedSkill.relative_path}</code>
              </p>
              <pre className="max-h-96 overflow-x-auto overflow-y-auto rounded border bg-muted/30 p-3 wrap-break-word whitespace-pre-wrap">
                {loadedSkill.text}
              </pre>
              {loadedSkill.references && loadedSkill.references.length > 0 && (
                <div className="space-y-2 border-t pt-3">
                  <p className="font-semibold">
                    Referências verificadas ({loadedSkill.references.length})
                  </p>
                  {loadedSkill.references.map((ref) => (
                    <details
                      key={ref.relative_path}
                      className="rounded border bg-muted/20 p-2"
                    >
                      <summary className="cursor-pointer font-medium break-all">
                        {ref.relative_path}
                        {uiMode === "engineering"
                          ? ` (${ref.sha256.slice(0, 12)}…)`
                          : ""}
                      </summary>
                      <pre className="mt-2 max-h-60 overflow-x-auto overflow-y-auto wrap-break-word whitespace-pre-wrap">
                        {ref.text}
                      </pre>
                    </details>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
