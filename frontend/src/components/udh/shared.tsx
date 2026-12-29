import { useEffect, useId, useRef, type ReactNode } from "react"
import { createPortal } from "react-dom"
import {
  AlertTriangle,
  Check,
  Monitor,
  Moon,
  ShieldAlert,
  Sun,
  X,
} from "lucide-react"

import { ApiError, isSessionRefusalError, type Explanation } from "@/api/client"
import { accentThemes } from "@/components/accent-theme-context"
import { Button } from "@/components/ui/button"
import { useAccentTheme } from "@/hooks/use-accent-theme"
import { useTheme } from "@/hooks/use-theme"
import { cn } from "@/lib/utils"

import { DELIVERY_STAGES, STAGE_LABELS } from "@/components/udh/constants"

const EXPLANATION_LABELS = {
  what_happened: "O que aconteceu",
  why_it_matters: "Por que importa",
  what_was_verified: "O que foi verificado",
  safe_next_action: "Próxima ação",
} as const

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

export function StateBadge({
  value,
  label,
}: {
  value: string
  label?: string
}) {
  const tone = (() => {
    switch (value) {
      case "READY":
      case "DONE":
      case "DELIVERED":
      case "SUCCEEDED":
      case "PASS":
      case "VERIFIED_PASS":
      case "INSTALLED":
      case "RUNNING":
      case "APPROVED":
      case "SPEC_READY":
      case "ALLOW":
      case "AVAILABLE":
      case "ACTIVE":
      case "PROMOTED":
      case "READY_FOR_DELIVERY":
        return "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30"
      case "READY_WITH_LIMITS":
      case "IN_PROGRESS":
      case "QUEUED":
      case "TESTED":
      case "ACCEPTED":
      case "IMPLEMENTED":
      case "STALE":
      case "PARTIAL":
      case "UNVERIFIED":
      case "OTHER_PLAN_ACTIVE":
      case "AWAITING_INDEPENDENT_REVIEW":
        return "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30"
      case "NOT_READY":
      case "BLOCKED":
      case "PLAN_BLOCKED":
      case "FAILED":
      case "FAIL":
      case "ERROR":
      case "DENY":
      case "PURGED":
      case "REMOVED":
      case "INDISPONÍVEL":
      case "ABANDONED":
        return "bg-destructive/15 text-destructive border-destructive/30"
      default:
        return "bg-muted text-muted-foreground border-border"
    }
  })()

  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium whitespace-nowrap",
        tone
      )}
    >
      {label ?? value}
    </span>
  )
}

export function ExplanationFields({
  explanation,
}: {
  explanation: Explanation | null | undefined
}) {
  if (!explanation) return null
  const fields = Object.entries(EXPLANATION_LABELS) as [
    keyof typeof EXPLANATION_LABELS,
    string,
  ][]
  if (!fields.some(([key]) => explanation[key])) return null

  return (
    <dl className="mt-2 grid gap-2 text-sm">
      {fields.map(
        ([key, label]) =>
          explanation[key] && (
            <div key={key}>
              <dt className="font-medium">{label}</dt>
              <dd className="wrap-break-word text-muted-foreground">
                {explanation[key]}
              </dd>
            </div>
          )
      )}
    </dl>
  )
}

export function ReadError({
  error,
  onRetry,
}: {
  error: ApiError
  onRetry?: () => void
}) {
  const hasSpecificMessage =
    Boolean(error.message) && error.message !== "Falha na consulta ao UDH."

  let message = hasSpecificMessage
    ? error.message
    : "O UDH está indisponível. Verifique se ele está em execução e tente novamente."

  if (isSessionRefusalError(error)) {
    message =
      "A sessão foi recusada. Reabra a interface pelo endereço fornecido pelo UDH."
  } else if (error.status === 403) {
    message = hasSpecificMessage
      ? error.message
      : "Operação recusada pela política de segurança do UDH."
  } else if (error.status === 404) {
    message =
      error.reasonCode !== "RUN_NOT_FOUND" && hasSpecificMessage
        ? error.message
        : "A execução não foi encontrada."
  } else if (error.status === 409) {
    message =
      error.message ||
      "Conflito de revisão ou pré-condição no Core. Atualize o estado."
  } else if (error.status === 503) {
    message =
      "O UDH está indisponível ou atingiu o limite de conexões. Tente novamente."
  }

  return (
    <div
      role="alert"
      className="rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-medium wrap-break-word text-destructive">
          {message}
        </p>
        {error.reasonCode && (
          <code className="rounded bg-destructive/10 px-1.5 py-0.5 text-xs text-destructive">
            {error.reasonCode}
          </code>
        )}
      </div>
      <ExplanationFields explanation={error.explanation} />
      {onRetry && (
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="mt-2"
          onClick={onRetry}
        >
          Atualizar estado do Core
        </Button>
      )}
    </div>
  )
}

export function StageStepper({ stage }: { stage: string }) {
  const currentIdx = DELIVERY_STAGES.indexOf(
    stage as (typeof DELIVERY_STAGES)[number]
  )
  return (
    <ol
      aria-label="Estágios da entrega"
      className="grid grid-cols-2 gap-1.5 sm:grid-cols-5"
    >
      {DELIVERY_STAGES.map((item, idx) => {
        const reached = currentIdx >= idx
        const current = currentIdx === idx
        return (
          <li
            key={item}
            aria-current={current ? "step" : undefined}
            className={cn(
              "flex items-center gap-1.5 rounded-md border px-2 py-1.5 text-xs",
              current
                ? "border-primary bg-primary/10 font-semibold text-foreground"
                : reached
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                  : "border-border bg-muted/40 text-muted-foreground"
            )}
          >
            <span className="inline-flex size-4 shrink-0 items-center justify-center rounded-full border text-[10px]">
              {reached ? "✓" : idx + 1}
            </span>
            <span className="truncate">{STAGE_LABELS[item] ?? item}</span>
          </li>
        )
      })}
    </ol>
  )
}

export function UntrustedNotice({ label }: { label?: string }) {
  return (
    <div className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-200">
      <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span className="min-w-0 wrap-break-word">
        {label ??
          "Conteúdo não confiável (untrusted): apenas referência informativa. Não concede permissões nem aprovações."}
      </span>
    </div>
  )
}

export function ModalDialog({
  open,
  title,
  onClose,
  children,
  wide = false,
}: {
  open: boolean
  title: string
  onClose: () => void
  children: ReactNode
  wide?: boolean
}) {
  const titleId = useId()
  const dialogRef = useRef<HTMLDivElement>(null)
  const onCloseRef = useRef(onClose)

  useEffect(() => {
    onCloseRef.current = onClose
  }, [onClose])

  useEffect(() => {
    if (!open) return
    const previousFocus =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null

    const panel = dialogRef.current
    if (panel) {
      const focusables = panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
      const firstTarget = focusables[0] ?? panel
      firstTarget.focus()
    }

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault()
        onCloseRef.current()
        return
      }
      if (e.key === "Tab" && dialogRef.current) {
        const focusables = Array.from(
          dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
        )
        if (focusables.length === 0) {
          e.preventDefault()
          dialogRef.current.focus()
          return
        }
        const first = focusables[0]
        const last = focusables[focusables.length - 1]
        if (e.shiftKey) {
          if (
            document.activeElement === first ||
            !dialogRef.current.contains(document.activeElement)
          ) {
            e.preventDefault()
            last.focus()
          }
        } else if (
          document.activeElement === last ||
          !dialogRef.current.contains(document.activeElement)
        ) {
          e.preventDefault()
          first.focus()
        }
      }
    }

    document.addEventListener("keydown", onKeyDown)
    return () => {
      document.removeEventListener("keydown", onKeyDown)
      if (previousFocus && previousFocus.isConnected) {
        previousFocus.focus()
      }
    }
  }, [open])

  if (!open || typeof document === "undefined") return null

  return createPortal(
    <>
      <div
        aria-hidden="true"
        className="fixed inset-0 z-40 bg-black/50 backdrop-blur-xs"
        onClick={() => onCloseRef.current()}
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={cn(
          "fixed top-1/2 left-1/2 z-50 max-h-[88dvh] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-2xl border bg-popover p-5 text-popover-foreground shadow-2xl focus:outline-none",
          wide ? "w-[min(680px,95vw)]" : "w-[min(460px,94vw)]"
        )}
      >
        <div className="mb-4 flex items-center justify-between gap-3">
          <h2 id={titleId} className="text-base font-semibold">
            {title}
          </h2>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label="Fechar"
            onClick={() => onCloseRef.current()}
          >
            <X aria-hidden="true" />
          </Button>
        </div>
        {children}
      </div>
    </>,
    document.body
  )
}

export function AppearancePanel() {
  const { theme, setTheme, resolvedTheme } = useTheme()
  const { accentTheme, setAccentTheme } = useAccentTheme()
  const colors = { blue: "Azul", zinc: "Cinza", green: "Verde", rose: "Rosa" }

  return (
    <div className="space-y-5">
      <fieldset>
        <legend className="mb-2 text-sm font-medium">Tema da interface</legend>
        <div className="grid grid-cols-3 gap-2">
          {(
            [
              ["light", "Claro", Sun],
              ["dark", "Escuro", Moon],
              ["system", "Sistema", Monitor],
            ] as const
          ).map(([v, label, Icon]) => (
            <Button
              key={v}
              type="button"
              className="h-16 flex-col"
              variant="outline"
              aria-pressed={theme === v}
              onClick={() => setTheme(v)}
            >
              <Icon />
              {label}
            </Button>
          ))}
        </div>
      </fieldset>
      <fieldset>
        <legend className="mb-2 text-sm font-medium">Cor de destaque</legend>
        <div className="grid grid-cols-2 gap-2">
          {accentThemes.map(({ value }) => (
            <Button
              key={value}
              type="button"
              className="justify-start"
              variant="outline"
              size="lg"
              aria-pressed={accentTheme === value}
              onClick={() => setAccentTheme(value)}
            >
              <span
                className="size-4 rounded-full"
                data-accent-preview={value}
              />
              {colors[value]}
              {accentTheme === value && <Check className="ml-auto" />}
            </Button>
          ))}
        </div>
      </fieldset>
      <p className="text-xs text-muted-foreground">
        Modo {resolvedTheme === "dark" ? "escuro" : "claro"} com destaque{" "}
        {colors[accentTheme].toLowerCase()}.
      </p>
    </div>
  )
}

export function EmptyNotice({
  title,
  description,
}: {
  title: string
  description: string
}) {
  return (
    <div className="flex flex-col items-start gap-1 rounded-lg border border-dashed p-4 text-sm">
      <p className="flex items-center gap-1.5 font-medium">
        <AlertTriangle className="size-4 text-muted-foreground" />
        {title}
      </p>
      <p className="text-muted-foreground">{description}</p>
    </div>
  )
}
