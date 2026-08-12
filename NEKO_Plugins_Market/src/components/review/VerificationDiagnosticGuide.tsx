import { copy } from "../../i18n/index.js";
import { Check, Copy } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { notifySuccess, reportError } from "@/lib/error-reporting";

interface VerificationDiagnosticGuideProps {
  presentation: {
    guidance: string;
    actionSteps: readonly string[];
    workflowTemplate: string | null;
  };
  className?: string;
}

export function VerificationDiagnosticGuide({
  presentation,
  className = "",
}: VerificationDiagnosticGuideProps) {
  const [copied, setCopied] = useState(false);

  async function copyWorkflowTemplate() {
    if (!presentation.workflowTemplate) return;
    try {
      await navigator.clipboard.writeText(presentation.workflowTemplate);
      setCopied(true);
      notifySuccess(copy("review:auto.verificationDiagnosticGuide.standardVerifyWorkflowTemplateCopied"));
      window.setTimeout(() => setCopied(false), 1800);
    } catch (error) {
      reportError(error, {
        title: copy("review:auto.verificationDiagnosticGuide.failedToCopyWorkflowTemplate"),
        severity: "warn",
        context: {
          module: "verificationDiagnosticGuide",
          action: "copyWorkflowTemplate",
        },
      });
    }
  }

  return (
    <div className={className}>
      <p className="text-sm leading-6 text-slate-400">{presentation.guidance}</p>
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
      {presentation.workflowTemplate && (
        <div className="relative mt-4 overflow-hidden rounded-lg border border-slate-700 bg-slate-950/80">
          <div className="flex items-center justify-between gap-3 border-b border-slate-800 px-3 py-2">
            <span className="font-mono text-xs text-slate-500">
              {copy("review:auto.verificationDiagnosticGuide.mergedIntoGithubWorkflowsVerifyYmlMinimalComplete")}
            </span>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-7 text-xs"
              onClick={() => void copyWorkflowTemplate()}
            >
              {copied ? <Check className="mr-1.5 h-3.5 w-3.5" /> : <Copy className="mr-1.5 h-3.5 w-3.5" />}
              {copied ? copy("review:auto.verificationDiagnosticGuide.copied") : copy("review:auto.verificationDiagnosticGuide.copyTemplate")}
            </Button>
          </div>
          <pre className="max-h-80 overflow-auto p-4 text-xs leading-5 text-slate-300">
            <code>{presentation.workflowTemplate}</code>
          </pre>
        </div>
      )}
    </div>
  );
}
