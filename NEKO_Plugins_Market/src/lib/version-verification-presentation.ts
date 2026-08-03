export type VersionVerificationPresentation = {
  label: string;
  description: string;
  tone: "success" | "warning" | "danger" | "neutral";
};

export function presentVersionVerification(
  status: string,
  summary?: string | null,
): VersionVerificationPresentation {
  if (status === "passed") {
    return {
      label: "GitHub Actions 已验证",
      description: summary || "标准 GitHub Actions 发布证据已通过校验",
      tone: "success",
    };
  }
  if (status === "failed") {
    return {
      label: "验证失败",
      description: summary || "发布验证未通过",
      tone: "danger",
    };
  }
  if (status === "pending") {
    return {
      label: "等待验证",
      description: summary || "发布验证尚未完成",
      tone: "neutral",
    };
  }
  return {
    label: "未自动验证",
    description: summary || "此版本没有标准 GitHub Actions 发布证据",
    tone: "warning",
  };
}
