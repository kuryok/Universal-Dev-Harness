import { requireSafeSegment, SKILL_ID_RE, type Client } from "../client"
import type {
  DocCatalogEntry,
  DocExcerpt,
  SkillCatalogEntry,
  TrustBoundary,
} from "../types"

export type DocQuery = {
  rel_path: string
  line_start?: number
  line_end?: number | null
  section?: string | null
  page_start?: number | null
  page_end?: number | null
}

export function createKnowledgeApi(client: Client) {
  return {
    listDocs: (signal?: AbortSignal) =>
      client.get<{ docs: DocCatalogEntry[]; trust_boundary: TrustBoundary }>(
        "/api/docs",
        signal
      ),

    readDoc: (query: DocQuery, signal?: AbortSignal) =>
      client.post<{ excerpt: DocExcerpt }>("/api/docs/read", query, signal),

    readDocsBatch: (queries: DocQuery[], signal?: AbortSignal) =>
      client.post<Record<string, unknown>>(
        "/api/docs/read-batch",
        { queries },
        signal
      ),

    listSkills: (
      phase: "DISCOVER" | "SPEC" | "PLAN" | "REVIEW",
      stackProfile?: string,
      signal?: AbortSignal
    ) => {
      const q = new URLSearchParams({ phase })
      if (stackProfile) q.set("stack_profile", stackProfile)
      return client.get<{
        phase: string
        stack_profile: string | null
        skills: SkillCatalogEntry[]
        trust_boundary: TrustBoundary
      }>(`/api/skills?${q.toString()}`, signal)
    },

    getSkill: (
      skillId: string,
      phase: "DISCOVER" | "SPEC" | "PLAN" | "REVIEW",
      stackProfile?: string,
      signal?: AbortSignal
    ) => {
      const safeSkillId = requireSafeSegment(skillId, "skill_id", SKILL_ID_RE)
      const q = new URLSearchParams({ phase })
      if (stackProfile) q.set("stack_profile", stackProfile)
      return client.get<{
        skill: {
          skill_id: string
          relative_path: string
          sha256: string
          size_bytes: number
          text: string
          trust_boundary: TrustBoundary
          references: Array<{
            relative_path: string
            sha256: string
            size_bytes: number
            text: string
            trust_boundary: TrustBoundary
          }>
        }
      }>(
        `/api/skills/${encodeURIComponent(safeSkillId)}?${q.toString()}`,
        signal
      )
    },
  }
}
