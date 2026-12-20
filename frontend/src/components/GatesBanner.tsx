import { CircleCheck, CircleX } from 'lucide-react'

import { cn } from '@/lib/utils'

export interface GateCheck {
  name: string
  passed: boolean
  detail: string
}

export interface GatesResult {
  gates_passed: boolean
  reasons: string[]
  runs: Record<string, { gates_passed: boolean; reasons: string[]; checks: GateCheck[] }>
}

const CHECK_LABEL: Record<string, string> = {
  valid_json: 'Valid JSON',
  beats_base: 'Beats base',
  all_fields_present: 'Every schema field reported',
}

/** Quality-gate result for the trained runs in an eval: success with the checks, or danger with every reason. */
export function GatesBanner({ gates, className }: { gates: GatesResult; className?: string }) {
  const runs = Object.entries(gates.runs)
  const passed = gates.gates_passed
  const Icon = passed ? CircleCheck : CircleX
  return (
    <div
      role={passed ? 'status' : 'alert'}
      className={cn(
        'grid grid-cols-[auto_1fr] items-start gap-3 rounded-lg border px-4 py-3.5',
        passed ? 'border-success/35 bg-success-soft' : 'border-danger/35 bg-danger-soft',
        className,
      )}
    >
      <Icon className={cn('mt-0.5 size-[18px]', passed ? 'text-success' : 'text-danger')} aria-hidden="true" />
      <div className="grid gap-2">
        {runs.map(([run, result]) => {
          const failed = result.checks.filter((c) => !c.passed)
          const ok = result.checks.filter((c) => c.passed)
          return (
            <div key={run}>
              <h4 className="m-0 mb-0.5 text-sm font-semibold">
                Quality gates {result.gates_passed ? 'passed' : 'failed'} for {run}
                {result.gates_passed ? '' : ` (${failed.length} of ${result.checks.length})`}
              </h4>
              {result.gates_passed ? (
                <p className="m-0 text-sm">{result.checks.map((c) => c.detail).join(' · ')}</p>
              ) : (
                <>
                  <ul className="m-0 mt-1 pl-[18px] text-sm">
                    {failed.map((c) => (
                      <li key={c.name}>
                        <span className="font-medium">{CHECK_LABEL[c.name] ?? c.name}:</span> {c.detail}
                      </li>
                    ))}
                  </ul>
                  {ok.length ? (
                    <p className="m-0 mt-1 text-sm">
                      Passed: {ok.map((c) => `${CHECK_LABEL[c.name] ?? c.name} (${c.detail})`).join('; ')}. Reasons are also
                      written to report.md.
                    </p>
                  ) : null}
                </>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}
