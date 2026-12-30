import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, expect, it, vi } from "vitest"

import App from "@/App"
import { createClient } from "@/api/client"
import { createUdhApi } from "@/api/endpoints"
import type { ProjectsListResponse } from "@/api/types"
import { AccentThemeProvider } from "@/components/accent-theme-provider"
import { ThemeProvider } from "@/components/theme-provider"
import { ProjectSwitcher } from "./ProjectSwitcher"

const token = "c".repeat(64)
const projA = "00000000-0000-4000-8000-0000000000a1"
const projB = "00000000-0000-4000-8000-0000000000b2"
const request = vi.fn<typeof fetch>()

const caps = {
  has_workspace: true,
  has_git_dir: false,
  has_docs_root: false,
  has_protected_data_root: false,
  has_exports_root: false,
  discovery_enabled: false,
}

afterEach(() => {
  vi.unstubAllGlobals()
  request.mockReset()
})

it("renders read-only indicator in legacy mode without creation or switch controls", async () => {
  vi.stubGlobal("fetch", request)
  request.mockResolvedValue(
    Response.json({
      multi_project_enabled: false,
      active_project_id: "default",
      total: 1,
      projects: [
        {
          project_id: "default",
          name: "Projeto padrão",
          description: "",
          managed: false,
          active: true,
          created_at: null,
          schema_version: 13,
          capabilities: { ...caps, has_workspace: false },
        },
      ],
    })
  )
  const api = createUdhApi(createClient(token))
  render(
    <ProjectSwitcher api={api} uiMode="guided" onProjectSwitched={vi.fn()} />
  )

  expect(await screen.findByText("Projeto padrão")).toBeInTheDocument()
  expect(
    screen.queryByRole("button", { name: /Alternar projeto/i })
  ).not.toBeInTheDocument()
})

it("creates a project, renders untrusted text safely, shows engineering metadata, handles 409 busy, and restores focus on Escape", async () => {
  vi.stubGlobal("fetch", request)
  const payload: ProjectsListResponse = {
    multi_project_enabled: true,
    active_project_id: projA,
    total: 1,
    projects: [
      {
        project_id: projA,
        name: "Projeto Alfa",
        description: "Inicial",
        managed: true,
        active: true,
        created_at: "2026-12-30T10:00:00Z",
        schema_version: 13,
        capabilities: caps,
      },
    ],
  }
  let created = false
  let busy = true

  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/projects" && method === "GET") {
      return Promise.resolve(
        Response.json(
          created
            ? {
                ...payload,
                total: 2,
                projects: [
                  ...payload.projects,
                  {
                    project_id: projB,
                    name: "Projeto Beta",
                    description: "<img src=x onerror=alert(1)>",
                    managed: true,
                    active: false,
                    created_at: "2026-12-30T10:05:00Z",
                    schema_version: 13,
                    capabilities: caps,
                  },
                ],
              }
            : payload
        )
      )
    }
    if (url === "/api/projects" && method === "POST") {
      created = true
      return Promise.resolve(
        Response.json(
          {
            active_project_id: projA,
            project: {
              project_id: projB,
              name: "Projeto Beta",
              description: "<img src=x onerror=alert(1)>",
              managed: true,
              active: false,
              created_at: "2026-12-30T10:05:00Z",
              schema_version: 13,
              capabilities: caps,
            },
          },
          { status: 201 }
        )
      )
    }
    if (url === `/api/projects/${projB}/select` && method === "POST") {
      if (busy) {
        return Promise.resolve(
          Response.json(
            {
              error: "Ocupado",
              reason_code: "PROJECT_SWITCH_BUSY",
              explanation: { category: "FUNCTIONAL_FAILURE" },
            },
            { status: 409 }
          )
        )
      }
      return Promise.resolve(
        Response.json({
          active_project_id: projB,
          switched: true,
          project: {
            project_id: projB,
            name: "Projeto Beta",
            description: "<img src=x onerror=alert(1)>",
            managed: true,
            active: true,
            created_at: "2026-12-30T10:05:00Z",
            schema_version: 13,
            capabilities: caps,
          },
        })
      )
    }
    return Promise.resolve(Response.json({}))
  })

  const onSwitched = vi.fn()
  const api = createUdhApi(createClient(token))
  render(
    <ProjectSwitcher
      api={api}
      uiMode="engineering"
      onProjectSwitched={onSwitched}
    />
  )

  const trigger = await screen.findByRole("button", {
    name: /Alternar projeto/i,
  })
  expect(trigger).toHaveTextContent("Projeto Alfa")

  await userEvent.setup().click(trigger)
  expect(await screen.findByText(projA)).toBeInTheDocument()
  expect(screen.getByText("v13")).toBeInTheDocument()
  expect(screen.getByText("Workspace: sim")).toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: /Novo projeto/i }))
  fireEvent.change(screen.getByLabelText("Nome do projeto"), {
    target: { value: "Projeto Beta" },
  })
  fireEvent.change(screen.getByLabelText("Descrição (opcional)"), {
    target: { value: "<img src=x onerror=alert(1)>" },
  })
  fireEvent.click(screen.getByRole("button", { name: "Criar projeto" }))

  expect(
    await screen.findByText(/Projeto "Projeto Beta" criado/i)
  ).toBeInTheDocument()
  expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeInTheDocument()
  expect(document.querySelectorAll("img")).toHaveLength(0)

  // 409 PROJECT_SWITCH_BUSY keeps current project
  fireEvent.click(screen.getByRole("button", { name: "Selecionar" }))
  expect(
    await screen.findByText(/operação ativa no projeto atual/i)
  ).toBeInTheDocument()
  expect(onSwitched).not.toHaveBeenCalled()

  // Escape closes modal and restores focus to trigger
  fireEvent.keyDown(document, { key: "Escape" })
  await waitFor(() =>
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
  )
  expect(trigger).toHaveFocus()

  // When idle, switch succeeds
  busy = false
  fireEvent.click(trigger)
  fireEvent.click(await screen.findByRole("button", { name: "Selecionar" }))
  await waitFor(() => expect(onSwitched).toHaveBeenCalledWith(projB))
})

it("remounts workspace and resets jobs/events when switching projects in App", async () => {
  vi.stubGlobal("fetch", request)
  let active = projA

  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/projects" && method === "GET") {
      return Promise.resolve(
        Response.json({
          multi_project_enabled: true,
          active_project_id: active,
          total: 2,
          projects: [
            {
              project_id: projA,
              name: "Projeto A",
              description: "",
              managed: true,
              active: active === projA,
              created_at: "2026-12-30T10:00:00Z",
              schema_version: 13,
              capabilities: caps,
            },
            {
              project_id: projB,
              name: "Projeto B",
              description: "",
              managed: true,
              active: active === projB,
              created_at: "2026-12-30T10:01:00Z",
              schema_version: 13,
              capabilities: caps,
            },
          ],
        })
      )
    }
    if (url === `/api/projects/${projB}/select` && method === "POST") {
      active = projB
      return Promise.resolve(
        Response.json({
          active_project_id: projB,
          switched: true,
          project: {
            project_id: projB,
            name: "Projeto B",
            description: "",
            managed: true,
            active: true,
            created_at: "2026-12-30T10:01:00Z",
            schema_version: 13,
            capabilities: caps,
          },
        })
      )
    }
    if (url === "/api/overview") {
      return Promise.resolve(
        Response.json({
          health: {
            overall_status: "READY",
            status_label: "Pronto",
            checks_total: 4,
            checks_ready: 4,
            alerts: [],
          },
          counts: {
            PENDING: active === projA ? 1 : 0,
            IN_PROGRESS: 0,
            BLOCKED: 0,
            DONE: 0,
          },
          runs: [],
          has_default_at: false,
          has_trusted_smoke_checks: false,
        })
      )
    }
    if (url.startsWith("/api/runs?")) {
      const runs =
        active === projA
          ? [
              {
                run_id: "00000000-0000-4000-8000-0000000000f1",
                spec_id: "RunExclusivaProjetoA",
                spec_version: "1",
                ticket_id: null,
                mode: "FAST",
                state: "PENDING",
                revision: 0,
                created_at: "2026-12-30T10:00:00Z",
              },
            ]
          : []
      return Promise.resolve(
        Response.json({
          runs,
          limit: 10,
          offset: 0,
          total: runs.length,
          has_more: false,
        })
      )
    }
    if (url.startsWith("/api/jobs?")) {
      const jobs =
        active === projA
          ? [
              {
                job_id: "00000000-0000-4000-8000-000000000091",
                kind: "DOCTOR_CONFORMANCE",
                status: "SUCCEEDED",
                request_id: "job-a",
                run_id: null,
                created_at: "2026-12-30T10:00:00Z",
              },
            ]
          : []
      return Promise.resolve(
        Response.json({
          jobs,
          total: jobs.length,
          limit: 30,
          offset: 0,
          has_more: false,
        })
      )
    }
    if (url.startsWith("/api/events?")) {
      const events =
        active === projA
          ? [
              {
                seq: 1,
                event_type: "JOB_SUCCEEDED",
                created_at: "2026-12-30T10:00:00Z",
                job_id: "00000000-0000-4000-8000-000000000091",
                job_kind: "DOCTOR_CONFORMANCE",
                job_status: "SUCCEEDED",
                run_id: null,
                reason_code: null,
                summary: "Concluído",
              },
            ]
          : []
      return Promise.resolve(
        Response.json({
          events,
          latest_seq: events.length,
          oldest_seq: events.length ? 1 : null,
          has_more: false,
          truncated: false,
        })
      )
    }
    return Promise.resolve(Response.json({}))
  })

  render(
    <ThemeProvider>
      <AccentThemeProvider>
        <App token={token} />
      </AccentThemeProvider>
    </ThemeProvider>
  )

  expect(
    await screen.findByRole("button", { name: /RunExclusivaProjetoA/i })
  ).toBeInTheDocument()

  const trigger = await screen.findByRole("button", {
    name: /Alternar projeto/i,
  })
  fireEvent.click(trigger)
  fireEvent.click(await screen.findByRole("button", { name: "Selecionar" }))

  expect(
    await screen.findByText(/nenhuma execução encontrada/i)
  ).toBeInTheDocument()
  expect(
    screen.queryByRole("button", { name: /RunExclusivaProjetoA/i })
  ).not.toBeInTheDocument()
})

it("preserves multi-project state and active project if post-select refresh transiently fails", async () => {
  vi.stubGlobal("fetch", request)
  let listCalls = 0
  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/projects" && method === "GET") {
      listCalls += 1
      if (listCalls >= 3) {
        return Promise.reject(new TypeError("transient failure"))
      }
      return Promise.resolve(
        Response.json({
          multi_project_enabled: true,
          active_project_id: projA,
          total: 2,
          projects: [
            {
              project_id: projA,
              name: "Projeto A",
              description: "",
              managed: true,
              active: true,
              created_at: "2026-12-30T10:00:00Z",
              schema_version: 13,
              capabilities: caps,
            },
            {
              project_id: projB,
              name: "Projeto B",
              description: "",
              managed: true,
              active: false,
              created_at: "2026-12-30T10:01:00Z",
              schema_version: 13,
              capabilities: caps,
            },
          ],
        })
      )
    }
    if (url === `/api/projects/${projB}/select` && method === "POST") {
      return Promise.resolve(
        Response.json({
          active_project_id: projB,
          switched: true,
          project: {
            project_id: projB,
            name: "Projeto B",
            description: "",
            managed: true,
            active: true,
            created_at: "2026-12-30T10:01:00Z",
            schema_version: 13,
            capabilities: caps,
          },
        })
      )
    }
    return Promise.resolve(Response.json({}))
  })

  const onSwitched = vi.fn()
  const api = createUdhApi(createClient(token))
  render(
    <ProjectSwitcher api={api} uiMode="guided" onProjectSwitched={onSwitched} />
  )

  const trigger = await screen.findByRole("button", {
    name: /Alternar projeto/i,
  })
  fireEvent.click(trigger)
  fireEvent.click(await screen.findByRole("button", { name: "Selecionar" }))

  await waitFor(() => expect(onSwitched).toHaveBeenCalledWith(projB))
  expect(
    screen.getByRole("button", { name: /Alternar projeto/i })
  ).toHaveTextContent("Projeto B")
})
