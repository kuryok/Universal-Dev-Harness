import { useCallback, useEffect, useState } from "react"
import { BookOpen, FileText, RefreshCw, Sparkles } from "lucide-react"

import { ApiError } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import type {
  DocCatalogEntry,
  DocExcerpt,
  SkillCatalogEntry,
} from "@/api/types"
import { Button } from "@/components/ui/button"
import { ReadError, StateBadge, UntrustedNotice } from "@/components/udh/shared"

export function KnowledgeView({ api }: { api: UdhApi }) {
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

  const loadDocs = useCallback(async () => {
    setError(null)
    try {
      const res = await api.knowledge.listDocs()
      setDocs(res.docs)
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(null))
    }
  }, [api])

  const loadSkills = useCallback(async () => {
    setError(null)
    try {
      const res = await api.knowledge.listSkills(
        phase,
        stackProfile || undefined
      )
      setSkills(res.skills)
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(null))
    }
  }, [api, phase, stackProfile])

  useEffect(() => {
    let active = true
    if (subView === "docs") {
      void api.knowledge.listDocs().then(
        (res) => {
          if (active) {
            setDocs(res.docs)
            setError(null)
          }
        },
        (err: unknown) => {
          if (active) {
            setError(err instanceof ApiError ? err : new ApiError(null))
          }
        }
      )
    } else {
      void api.knowledge.listSkills(phase, stackProfile || undefined).then(
        (res) => {
          if (active) {
            setSkills(res.skills)
            setError(null)
          }
        },
        (err: unknown) => {
          if (active) {
            setError(err instanceof ApiError ? err : new ApiError(null))
          }
        }
      )
    }
    return () => {
      active = false
    }
  }, [api, subView, phase, stackProfile])

  async function readDoc(relPath: string) {
    setError(null)
    try {
      const parsedPageStart = pageStart.trim() ? Number(pageStart) : null
      const parsedPageEnd = pageEnd.trim() ? Number(pageEnd) : null
      const res = await api.knowledge.readDoc({
        rel_path: relPath,
        line_start: lineStart,
        line_end: lineEnd,
        ...(section.trim() ? { section: section.trim() } : {}),
        ...(parsedPageStart && Number.isInteger(parsedPageStart)
          ? { page_start: parsedPageStart }
          : {}),
        ...(parsedPageEnd && Number.isInteger(parsedPageEnd)
          ? { page_end: parsedPageEnd }
          : {}),
      })
      setSelectedDoc(relPath)
      setExcerpt(res.excerpt)
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(null))
    }
  }

  async function readBatch() {
    if (batchSelection.length === 0) return
    setError(null)
    try {
      const queries = batchSelection.map((relPath) => ({
        rel_path: relPath,
        line_start: lineStart,
        line_end: lineEnd,
      }))
      const res = await api.knowledge.readDocsBatch(queries)
      setBatchResult(res as { excerpts?: DocExcerpt[]; total_chars?: number })
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(null))
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card p-4">
        <div>
          <h2 className="text-lg font-semibold">
            Documentos &amp; Skills Autorizadas
          </h2>
          <p className="text-xs text-muted-foreground">
            Leitura sob demanda de <code>docs/</code> (MD/TXT/PDF) e catálogo
            verificado por SHA-256.
          </p>
        </div>
        <div className="flex gap-2">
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
          <section className="rounded-xl border bg-card p-4 lg:col-span-5">
            <div className="mb-3 flex items-center justify-between gap-2">
              <h3 className="text-sm font-semibold">Catálogo docs/</h3>
              <div className="flex items-center gap-1.5">
                {batchSelection.length > 0 && (
                  <Button
                    type="button"
                    size="xs"
                    variant="secondary"
                    onClick={() => void readBatch()}
                  >
                    Ler lote ({batchSelection.length})
                  </Button>
                )}
                <Button
                  type="button"
                  size="icon-sm"
                  variant="ghost"
                  onClick={() => void loadDocs()}
                >
                  <RefreshCw className="size-3.5" />
                </Button>
              </div>
            </div>
            {docs.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                Nenhum documento listado (verifique <code>--docs-root</code>).
              </p>
            ) : (
              <ul className="space-y-1.5">
                {docs.map((d) => {
                  const checked = batchSelection.includes(d.relative_path)
                  return (
                    <li
                      key={d.relative_path}
                      className="flex items-center gap-1.5"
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
                        disabled={d.supported === false}
                        aria-pressed={selectedDoc === d.relative_path}
                        className="h-auto min-w-0 flex-1 justify-between gap-2 px-3 py-2 text-left text-xs whitespace-normal aria-pressed:border-primary"
                        onClick={() => void readDoc(d.relative_path)}
                      >
                        <span className="flex items-center gap-1.5 wrap-break-word">
                          <FileText className="size-3.5 shrink-0" />
                          {d.relative_path}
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

          <section className="space-y-3 rounded-xl border bg-card p-4 lg:col-span-7">
            <h3 className="text-sm font-semibold">
              Leitor sob demanda {selectedDoc ? `· ${selectedDoc}` : ""}
            </h3>
            <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-5">
              <label className="grid gap-1">
                Linha inicial
                <input
                  type="number"
                  min={1}
                  value={lineStart}
                  onChange={(e) => setLineStart(Number(e.target.value) || 1)}
                  className="rounded border px-2 py-1"
                />
              </label>
              <label className="grid gap-1">
                Linha final
                <input
                  type="number"
                  min={1}
                  value={lineEnd}
                  onChange={(e) => setLineEnd(Number(e.target.value) || 120)}
                  className="rounded border px-2 py-1"
                />
              </label>
              <label className="grid gap-1">
                Pág. inicial (PDF)
                <input
                  type="number"
                  min={1}
                  placeholder="opc."
                  value={pageStart}
                  onChange={(e) => setPageStart(e.target.value)}
                  className="rounded border px-2 py-1"
                />
              </label>
              <label className="grid gap-1">
                Pág. final (PDF)
                <input
                  type="number"
                  min={1}
                  placeholder="opc."
                  value={pageEnd}
                  onChange={(e) => setPageEnd(e.target.value)}
                  className="rounded border px-2 py-1"
                />
              </label>
              <label className="grid gap-1">
                Seção (opcional)
                <input
                  value={section}
                  onChange={(e) => setSection(e.target.value)}
                  placeholder="Título MD"
                  className="rounded border px-2 py-1"
                />
              </label>
            </div>
            {selectedDoc && (
              <Button
                type="button"
                size="xs"
                onClick={() => void readDoc(selectedDoc)}
              >
                Recarregar trecho
              </Button>
            )}
            {excerpt ? (
              <div className="space-y-2">
                <p className="text-[11px] text-muted-foreground">
                  Linhas {excerpt.line_start}–{excerpt.line_end} de{" "}
                  {excerpt.total_lines}
                  {excerpt.truncated ? " (trecho truncado)" : ""}
                </p>
                <pre className="max-h-96 overflow-auto rounded-lg border bg-muted/30 p-3 text-xs whitespace-pre-wrap">
                  {excerpt.content}
                </pre>
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">
                Selecione um arquivo na lista para ler o trecho.
              </p>
            )}
            {batchResult?.excerpts && batchResult.excerpts.length > 0 && (
              <div className="space-y-2 border-t pt-3">
                <p className="text-xs font-semibold">
                  Leitura em lote ({batchResult.excerpts.length} trechos ·{" "}
                  {batchResult.total_chars ?? 0} caracteres)
                </p>
                {batchResult.excerpts.map((item, idx) => (
                  <div
                    key={`${item.relative_path}-${idx}`}
                    className="space-y-1 rounded-lg border bg-muted/20 p-2 text-xs"
                  >
                    <p className="font-medium">{item.relative_path}</p>
                    <pre className="max-h-40 overflow-auto whitespace-pre-wrap">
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
        <div className="space-y-4">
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
                className="flex flex-col justify-between gap-2 rounded-xl border bg-card p-4 text-xs"
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <p className="font-semibold">{s.skill_id}</p>
                    <StateBadge value={s.phases.join(", ")} />
                  </div>
                  <p className="mt-1 text-muted-foreground">
                    <code>{s.relative_path}</code>
                  </p>
                  <p className="text-[11px] text-muted-foreground">
                    SHA-256: <code>{s.sha256.slice(0, 16)}…</code>
                  </p>
                </div>
                <Button
                  type="button"
                  size="xs"
                  variant="outline"
                  onClick={() =>
                    void api.knowledge
                      .getSkill(s.skill_id, phase, stackProfile || undefined)
                      .then((res) => setLoadedSkill(res.skill))
                      .catch((err) =>
                        setError(
                          err instanceof ApiError ? err : new ApiError(null)
                        )
                      )
                  }
                >
                  Ler skill
                </Button>
              </div>
            ))}
          </div>

          {loadedSkill && (
            <div className="space-y-3 rounded-xl border bg-card p-4 text-xs">
              <p className="font-semibold">
                {loadedSkill.skill_id} ·{" "}
                <code>{loadedSkill.relative_path}</code>
              </p>
              <pre className="max-h-96 overflow-auto rounded border bg-muted/30 p-3 whitespace-pre-wrap">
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
                      <summary className="cursor-pointer font-medium">
                        {ref.relative_path} ({ref.sha256.slice(0, 12)}…)
                      </summary>
                      <pre className="mt-2 max-h-60 overflow-auto whitespace-pre-wrap">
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
