"""
插件验证工具
用于验证插件仓库命名规范等
"""
from app.i18n import tr
import re
from dataclasses import dataclass
from typing import Tuple, Optional
from urllib.parse import urlsplit


@dataclass(frozen=True)
class CanonicalGitHubRepository:
    owner: str
    repository: str

    @property
    def comparison_key(self) -> tuple[str, str]:
        return self.owner.casefold(), self.repository.casefold()


def parse_github_repository(repo_url: str) -> CanonicalGitHubRepository:
    if not repo_url:
        raise ValueError(tr('api.auto.plugin_validator.warehouseAddressCannotBeEmpty'))
    try:
        parsed = urlsplit(repo_url)
        port = parsed.port
    except ValueError as error:
        raise ValueError(tr('api.auto.plugin_validator.githubRepositoryAddressIsInvalid')) from error
    if parsed.scheme.casefold() != "https" or (parsed.hostname or "").casefold() != "github.com":
        raise ValueError(tr('api.auto.plugin_validator.onlySupportsStandardGithubHttpsRepositoryAddresses'))
    if parsed.username or parsed.password or port is not None:
        raise ValueError(tr('api.auto.plugin_validator.githubRepositoryAddressCannotContainCredentialsOrPorts'))
    if parsed.query or parsed.fragment:
        raise ValueError(tr('api.auto.plugin_validator.githubRepositoryAddressCannotContainQueryParametersOr'))
    parts = parsed.path.strip("/").split("/")
    if len(parts) != 2 or not all(parts):
        raise ValueError(tr('api.auto.plugin_validator.theGithubWarehouseAddressMustPointExactlyTo'))
    owner, repository = parts
    if repository.casefold().endswith(".git"):
        repository = repository[:-4]
    if not re.fullmatch(r"[A-Za-z0-9-]+", owner) or not re.fullmatch(
        r"[A-Za-z0-9._-]+", repository
    ):
        raise ValueError(tr('api.auto.plugin_validator.githubOwnerRepositoryFormatIsInvalid'))
    return CanonicalGitHubRepository(owner=owner, repository=repository)


def validate_github_repository_icon_url(icon_url: str, repo_url: str) -> None:
    """Ensure an icon is a raw file served from its own GitHub repository.

    GitHub's normal file page URLs are deliberately not accepted: they return HTML
    and redirect behaviour would make the final source harder to reason about.
    """
    repository = parse_github_repository(repo_url)
    try:
        parsed = urlsplit(icon_url)
        port = parsed.port
    except ValueError as error:
        raise ValueError("图标地址不是有效的 GitHub 原始文件地址") from error

    if (
        parsed.scheme.casefold() != "https"
        or parsed.username
        or parsed.password
        or port is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("图标地址必须是 HTTPS GitHub 原始文件地址，且不能包含凭证、端口或参数")

    parts = parsed.path.strip("/").split("/")
    if not all(parts):
        raise ValueError("图标地址必须指向仓库中的文件")

    hostname = (parsed.hostname or "").casefold()
    if hostname == "raw.githubusercontent.com" and len(parts) >= 4:
        owner, repo = parts[0], parts[1]
    elif hostname == "github.com" and len(parts) >= 5 and parts[2] == "raw":
        owner, repo = parts[0], parts[1]
    else:
        raise ValueError(
            "图标地址必须使用 raw.githubusercontent.com/<owner>/<repo>/... "
            "或 github.com/<owner>/<repo>/raw/... 格式"
        )

    if (owner.casefold(), repo.casefold()) != repository.comparison_key:
        raise ValueError("图标地址必须属于该插件的 GitHub 仓库")


class PluginValidator:
    """插件验证器"""
    
    # 插件仓库命名规范：n.e.k.o_plugin_xxx
    PLUGIN_REPO_PATTERN = re.compile(r'^n\.e\.k\.o_plugin_[a-z0-9_]+$', re.IGNORECASE)
    
    @staticmethod
    def validate_repo_name(repo_name: str) -> Tuple[bool, Optional[str]]:
        """
        验证插件仓库名称是否符合规范
        
        Args:
            repo_name: 仓库名称，如 "n.e.k.o_plugin_mijia"
            
        Returns:
            (是否有效, 错误信息)
        """
        if not repo_name:
            return False, "仓库名称不能为空"
        
        # 检查基本格式
        if not PluginValidator.PLUGIN_REPO_PATTERN.match(repo_name):
            return False, (
                "仓库名称不符合规范。"
                "正确格式：n.e.k.o_plugin_xxx，"
                "如：n.e.k.o_plugin_mijia, n.e.k.o_plugin_game"
            )
        
        return True, None
    
    @staticmethod
    def extract_plugin_name(repo_name: str) -> Optional[str]:
        """
        从仓库名称中提取插件名称
        
        Args:
            repo_name: 仓库名称，如 "n.e.k.o_plugin_mijia"
            
        Returns:
            插件名称，如 "mijia"
        """
        normalized = repo_name.casefold()
        if not normalized.startswith('n.e.k.o_plugin_'):
            return None
        
        # 提取 xxx 部分
        prefix = 'n.e.k.o_plugin_'
        return normalized[len(prefix):]
    
    @staticmethod
    def generate_repo_name(plugin_name: str) -> str:
        """
        根据插件名称生成仓库名称
        
        Args:
            plugin_name: 插件名称，如 "mijia"
            
        Returns:
            仓库名称，如 "n.e.k.o_plugin_mijia"
        """
        # 清理插件名称（只保留小写字母、数字和下划线）
        cleaned = re.sub(r'[^a-z0-9_]', '_', plugin_name.lower())
        return f"n.e.k.o_plugin_{cleaned}"
    
    @staticmethod
    def validate_github_url(repo_url: str) -> Tuple[bool, Optional[str]]:
        """
        验证 GitHub URL 是否符合插件仓库规范
        
        Args:
            repo_url: GitHub 仓库地址
            
        Returns:
            (是否有效, 错误信息)
        """
        try:
            repository = parse_github_repository(repo_url)
        except ValueError as error:
            return False, str(error)
        return PluginValidator.validate_repo_name(repository.repository)


def validate_plugin_repo(repo_url: str) -> Tuple[bool, Optional[str]]:
    """
    快捷函数：验证插件仓库
    
    Args:
        repo_url: GitHub 仓库地址
        
    Returns:
        (是否有效, 错误信息)
    """
    return PluginValidator.validate_github_url(repo_url)
