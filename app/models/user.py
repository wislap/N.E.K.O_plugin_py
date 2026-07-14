from sqlalchemy import Column, Integer, String, DateTime, Boolean
from sqlalchemy.orm import relationship

from app.core.database import Base
from app.core.time import utc_now


class User(Base):
    __tablename__ = "users"
    
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, nullable=False, index=True)
    email = Column(String(100), unique=True, nullable=False, index=True)
    # Local passwords are no longer used; this remains nullable for old schema
    # compatibility while Ory is the source of account truth.
    hashed_password = Column(String(255), nullable=True)
    auth_user_id = Column(String(255), unique=True, nullable=True, index=True)
    ory_subject = Column(String(255), unique=True, nullable=True, index=True)
    
    # 用户信息
    display_name = Column(String(100), nullable=True)
    avatar_url = Column(String(500), nullable=True)
    bio = Column(String(500), nullable=True)
    website = Column(String(200), nullable=True)
    
    # Market 访问状态属于 Market；授权角色和权限只从 Auth Domain 读取。
    is_active = Column(Boolean, default=True)
    must_change_password = Column(Boolean, default=False, nullable=False)
    
    # 时间戳
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
    last_login = Column(DateTime, nullable=True)
    email_verified_at = Column(DateTime, nullable=True)
    deleted_at = Column(DateTime, nullable=True)
    
    # 关系
    plugins = relationship("Plugin", back_populates="author")
    reviews = relationship("Review", back_populates="author")
    plugin_installs = relationship(
        "UserPluginInstall",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    plugin_likes = relationship(
        "PluginLike",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    
    def __repr__(self):
        return f"<User(id={self.id}, username='{self.username}')>"
    
    def has_permission(self, permission_code):
        """只使用当前请求从 Auth Domain 取得的权限，未准备时失败关闭。"""
        permissions = getattr(self, "_authorization_permissions", frozenset())
        return permission_code in permissions
    
    def has_any_permission(self, permission_codes):
        """检查用户是否有任意一个权限"""
        return any(self.has_permission(code) for code in permission_codes)
    
    def has_all_permissions(self, permission_codes):
        """检查用户是否拥有所有权限"""
        return all(self.has_permission(code) for code in permission_codes)

    @property
    def is_email_verified(self) -> bool:
        return self.email_verified_at is not None

    @property
    def email_verified(self) -> bool:
        return self.is_email_verified

    def get_all_permissions(self):
        """返回当前请求从 Auth Domain 取得的权限代码。"""
        return set(getattr(self, "_authorization_permissions", frozenset()))

    def set_authorization_access(self, *, permissions: set[str]) -> None:
        """附加 Auth Domain 为当前请求解析出的不可变授权上下文。"""
        self._authorization_permissions = frozenset(permissions)
        self._authorization_prepared = True

    @property
    def authorization_prepared(self) -> bool:
        return getattr(self, "_authorization_prepared", False) is True
