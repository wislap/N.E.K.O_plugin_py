"""管理后台通用系统设置模型。"""
from sqlalchemy import Column, Integer, String, Text, DateTime, Boolean

from app.core.database import Base
from app.core.time import utc_now


class SystemSetting(Base):
    """系统设置"""
    __tablename__ = 'system_settings'
    
    id = Column(Integer, primary_key=True, index=True)
    
    # 设置键值
    key = Column(String(100), unique=True, nullable=False, index=True)
    value = Column(Text, nullable=True)
    
    # 设置描述
    description = Column(String(500), nullable=True)
    
    # 是否在管理接口中隐藏值（存储层不提供加密）
    is_encrypted = Column(Boolean, default=False)
    
    # 设置分组
    group = Column(String(50), default='general', index=True)
    
    # 时间戳
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
    updated_by = Column(Integer, nullable=True)  # 最后修改者ID
    
    def __repr__(self):
        return f"<SystemSetting(key='{self.key}', group='{self.group}')>"
