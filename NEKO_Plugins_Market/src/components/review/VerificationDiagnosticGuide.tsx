import { copy } from "../../i18n/index.js";

interface VerificationDiagnosticGuideProps {
  presentation: {
    actionSteps: readonly string[];
    technicalMessage?: string | null;
  };
  className?: string;
}

export function VerificationDiagnosticGuide({
  presentation,
  className = "",
}: VerificationDiagnosticGuideProps) {
  return (
    <div className={className}>
      {presentation.actionSteps.length > 0 && (
        <ol className="mt-3 space-y-2 text-sm leading-6 text-slate-300">
          {presentation.actionSteps.map((step, index) => (
            <li key={step} className="flex gap-3">
              <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-blue-400/30 bg-blue-400/10 text-xs font-semibold text-blue-200">
                {index + 1}
              </span>
              <span>{step}</span>
            </li>
          ))}
        </ol>
      )}
      {presentation.technicalMessage && (
        <details className="mt-3 text-xs text-slate-500">
          <summary className="cursor-pointer select-none">
            {copy("review:auto.verificationDiagnosticGuide.technicalDetails")}
          </summary>
          <div className="mt-2 break-words rounded-md border border-slate-700/60 bg-slate-950/50 p-3 font-mono leading-5 text-slate-400">
            {presentation.technicalMessage}
          </div>
        </details>
      )}
    </div>
  );
}
