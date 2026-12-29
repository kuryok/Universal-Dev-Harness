export const RUN_STATES: Record<string, string> = {
  PENDING: "Pendente",
  IN_PROGRESS: "Em andamento",
  BLOCKED: "Bloqueada",
  DONE: "Concluída",
}

export const DELIVERY_STAGES = [
  "PENDING",
  "IMPLEMENTED",
  "TESTED",
  "ACCEPTED",
  "DELIVERED",
] as const

export const STAGE_LABELS: Record<string, string> = {
  PENDING: "Pendente",
  IMPLEMENTED: "Implementada",
  TESTED: "Testada",
  ACCEPTED: "Aceita",
  DELIVERED: "Entregue",
}
