import { Brand } from "@/components/shell/brand"

const STEPS = ["Read", "Classify", "Check", "Approve"]

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid min-h-svh lg:grid-cols-2">
      <div className="flex flex-col gap-4 p-6 md:p-10">
        <Brand />
        <div className="flex flex-1 items-center justify-center py-8">
          <div className="w-full max-w-sm">{children}</div>
        </div>
      </div>

      <div className="relative hidden overflow-hidden lg:block">
        <div className="from-primary to-chart-5 absolute inset-0 bg-gradient-to-br" />
        <div className="absolute -top-32 -right-24 size-[28rem] rounded-full bg-white/10 blur-3xl" />

        <div className="relative flex h-full flex-col justify-center gap-10 p-16 text-white">
          <div className="max-w-md space-y-4">
            <h2 className="text-4xl leading-tight font-semibold tracking-tight text-balance">
              Solve tickets, don&apos;t sort them.
            </h2>
            <p className="text-lg text-white/75">
              The model sorts every ticket and drafts a reply. Your team approves what goes out.
            </p>
          </div>

          <ol className="flex items-center gap-3 text-sm text-white/85">
            {STEPS.map((step, i) => (
              <li key={step} className="flex items-center gap-3">
                <span className="flex items-center gap-2">
                  <span className="flex size-6 items-center justify-center rounded-full bg-white/15 text-xs font-medium tabular-nums">
                    {i + 1}
                  </span>
                  {step}
                </span>
                {i < STEPS.length - 1 ? <span className="h-px w-6 bg-white/30" /> : null}
              </li>
            ))}
          </ol>
        </div>
      </div>
    </div>
  )
}
