import { ApiError, createRequestId, type Client } from "../client"
import type {
  CreateProjectResponse,
  ProjectDetailResponse,
  ProjectsListResponse,
  SelectProjectResponse,
} from "../types"

export const PROJECT_ID_RE =
  /^(?:default|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/

function hasControlChars(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i)
    if (code < 0x20 || code === 0x7f) return true
  }
  return false
}

export function requireProjectId(value: string): string {
  if (
    typeof value !== "string" ||
    !value ||
    hasControlChars(value) ||
    value.includes("..") ||
    value.includes("/") ||
    value.includes("\\") ||
    value.includes("%") ||
    !PROJECT_ID_RE.test(value)
  ) {
    throw new ApiError(null, {}, "Identificador de projeto inválido.")
  }
  return value
}

export function createProjectsApi(client: Client) {
  return {
    list: (signal?: AbortSignal) =>
      client.get<ProjectsListResponse>("/api/projects", signal),

    create: (params: {
      name: string
      description?: string
      request_id?: string
    }) =>
      client.post<CreateProjectResponse>("/api/projects", {
        name: params.name,
        ...(params.description !== undefined
          ? { description: params.description }
          : {}),
        request_id: params.request_id ?? createRequestId("project"),
      }),

    get: (projectId: string, signal?: AbortSignal) => {
      const safeId = requireProjectId(projectId)
      return client.get<ProjectDetailResponse>(
        `/api/projects/${safeId}`,
        signal
      )
    },

    select: (projectId: string) => {
      const safeId = requireProjectId(projectId)
      return client.post<SelectProjectResponse>(
        `/api/projects/${safeId}/select`,
        {}
      )
    },
  }
}
