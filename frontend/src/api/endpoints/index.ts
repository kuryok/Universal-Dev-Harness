import type { Client } from "../client"
import { createCoreApi } from "./core"
import { createDeliveryApi } from "./delivery"
import { createDependenciesApi } from "./dependencies"
import { createDiscoveryApi } from "./discovery"
import { createJobsApi } from "./jobs"
import { createKnowledgeApi } from "./knowledge"
import { createPlansApi } from "./plans"
import { createProjectsApi } from "./projects"

export function createUdhApi(client: Client) {
  return {
    client,
    core: createCoreApi(client),
    discovery: createDiscoveryApi(client),
    plans: createPlansApi(client),
    delivery: createDeliveryApi(client),
    dependencies: createDependenciesApi(client),
    knowledge: createKnowledgeApi(client),
    jobs: createJobsApi(client),
    projects: createProjectsApi(client),
  }
}

export type UdhApi = ReturnType<typeof createUdhApi>
