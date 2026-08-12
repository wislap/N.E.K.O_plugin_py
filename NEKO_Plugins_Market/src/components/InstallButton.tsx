import { copy } from "../i18n/index.js";
/**
 * InstallButton — 一键安装插件到本地 N.E.K.O 客户端
 *
 * 状态流转：
 * idle → probing → ready / offline
 * ready → installing → progress → success / error
 * offline → fallback (URI Scheme / 下载)
 */

import { useState, useEffect, useCallback } from "react"
import { nekoBridge, type InstallTask } from "@/lib/neko-bridge"

interface InstallButtonProps {
  pluginId: string
  version: string
  packageUrl: string
  packageSha256: string
  payloadHash?: string
  expectedPluginTomlId?: string
  channel?: string
  publishedAt?: string
  /** 外部控制：是否已安装 */
  isInstalled?: boolean
  onInstalled?: () => void
  className?: string
}

type ButtonState =
  | "idle"
  | "probing"
  | "ready"
  | "offline"
  | "no-token"
  | "installing"
  | "success"
  | "error"

export function InstallButton({
  pluginId,
  version,
  packageUrl,
  packageSha256,
  payloadHash,
  expectedPluginTomlId,
  channel,
  publishedAt,
  isInstalled: externalInstalled,
  onInstalled,
  className = "",
}: InstallButtonProps) {
  const [state, setState] = useState<ButtonState>("idle")
  const [progress, setProgress] = useState(0)
  const [message, setMessage] = useState("")
  const [error, setError] = useState("")

  // 探测客户端状态
  useEffect(() => {
    let cancelled = false

    async function probe() {
      setState("probing")
      const status = await nekoBridge.probe()
      if (cancelled) return

      if (!status) {
        setState("offline")
      } else if (!nekoBridge.hasToken) {
        setState("no-token")
      } else {
        setState("ready")
      }
    }

    probe()
    return () => { cancelled = true }
  }, [])

  // 处理安装进度
  const handleProgress = useCallback((task: InstallTask) => {
    setProgress(task.progress)
    setMessage(task.message)

    if (task.status === "completed") {
      setState("success")
      onInstalled?.()
    } else if (task.status === "failed") {
      setState("error")
      setError(task.error || copy("catalog:auto.installButton.installationFailed"))
    }
  }, [onInstalled])

  // 触发安装
  const handleInstall = useCallback(async () => {
    setState("installing")
    setProgress(0)
    setMessage(copy("catalog:auto.installButton.preparing"))
    setError("")

    const taskId = await nekoBridge.install(
      {
        package_url: packageUrl,
        package_sha256: packageSha256,
        payload_hash: payloadHash,
        plugin_id: pluginId,
        expected_plugin_toml_id: expectedPluginTomlId,
        version,
        channel,
        published_at: publishedAt,
        mode: "install",
        on_conflict: "rename",
      },
      handleProgress,
    )

    // 如果返回 null，说明走了 fallback（URI Scheme / 下载）
    if (!taskId) {
      setState("offline")
    }
  }, [
    packageUrl,
    packageSha256,
    payloadHash,
    pluginId,
    expectedPluginTomlId,
    version,
    channel,
    publishedAt,
    handleProgress,
  ])

  // 已安装状态
  if (externalInstalled) {
    return (
      <button
        disabled
        className={`install-btn install-btn--installed ${className}`}
      >
        {copy("catalog:auto.installButton.installed")}
      </button>
    )
  }

  // 根据状态渲染
  switch (state) {
    case "idle":
    case "probing":
      return (
        <button disabled className={`install-btn install-btn--loading ${className}`}>
          {copy("catalog:auto.installButton.underDetection")}
        </button>
      )

    case "ready":
      return (
        <button
          onClick={handleInstall}
          className={`install-btn install-btn--ready ${className}`}
        >
          {copy("catalog:auto.installButton.installIntoNeko")}
        </button>
      )

    case "no-token":
      return (
        <button
          onClick={handleInstall}
          className={`install-btn install-btn--warning ${className}`}
          title={copy("catalog:auto.installButton.notPairedWillTryToInstallUsingUri")}
        >
          {copy("catalog:auto.installButton.installIntoNeko")}
        </button>
      )

    case "offline":
      return (
        <div className="install-btn-group">
          <button
            onClick={handleInstall}
            className={`install-btn install-btn--offline ${className}`}
            title={copy("catalog:auto.installButton.clientNotDetectedWillAttemptToEvokeOr")}
          >
            {copy("catalog:auto.installButton.install")}
          </button>
          <a
            href={packageUrl}
            download
            className="install-btn install-btn--download"
            title={copy("catalog:auto.installButton.downloadTheNekoPluginFileDirectly")}
          >
            ↓
          </a>
        </div>
      )

    case "installing":
      return (
        <button disabled className={`install-btn install-btn--progress ${className}`}>
          <span className="install-btn__bar" style={{ width: `${progress * 100}%` }} />
          <span className="install-btn__text">
            {message || `${Math.round(progress * 100)}%`}
          </span>
        </button>
      )

    case "success":
      return (
        <button disabled className={`install-btn install-btn--success ${className}`}>
          {copy("catalog:auto.installButton.installationSuccessful")}
        </button>
      )

    case "error":
      return (
        <button
          onClick={handleInstall}
          className={`install-btn install-btn--error ${className}`}
          title={error}
        >
          {copy("catalog:auto.installButton.installationFailedTryAgain")}
        </button>
      )
  }
}
