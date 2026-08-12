"""管理后台通用系统设置服务。"""
from app.i18n import tr
from typing import Optional, Dict, Any, List
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, select

from app.models.system_setting import SystemSetting


class SystemSettingService:
    """系统设置服务"""
    
    DEFAULT_SETTINGS: Dict[str, Dict[str, Any]] = {}
    RETIRED_KEY_PREFIXES = ("smtp_",)
    RETIRED_GROUPS = frozenset({"smtp"})

    @classmethod
    def is_retired_key(cls, key: str) -> bool:
        return key.startswith(cls.RETIRED_KEY_PREFIXES)

    @classmethod
    def active_settings_clause(cls):
        """Return the database predicate shared by active-setting queries."""
        return and_(
            *(~SystemSetting.key.startswith(prefix) for prefix in cls.RETIRED_KEY_PREFIXES)
        )
    
    async def get_setting(self, db: AsyncSession, key: str) -> Optional[SystemSetting]:
        """获取设置"""
        if self.is_retired_key(key):
            return None
        result = await db.execute(
            select(SystemSetting).where(SystemSetting.key == key)
        )
        return result.scalar_one_or_none()
    
    async def get_setting_value(self, db: AsyncSession, key: str, default: Any = None) -> Any:
        """获取设置值"""
        setting = await self.get_setting(db, key)
        if setting:
            return setting.value
        # 返回默认值
        if key in self.DEFAULT_SETTINGS:
            return self.DEFAULT_SETTINGS[key]['value']
        return default
    
    async def set_setting(
        self,
        db: AsyncSession,
        key: str,
        value: str,
        updated_by: Optional[int] = None
    ) -> SystemSetting:
        """设置值"""
        if self.is_retired_key(key):
            raise ValueError(tr('api.auto.system_setting_service.settingItemHasBeenRetiredValue', value1=key))
        setting = await self.get_setting(db, key)
        
        if setting:
            setting.value = value
            setting.updated_by = updated_by
        else:
            # 创建新设置
            default_config = self.DEFAULT_SETTINGS.get(key, {})
            setting = SystemSetting(
                key=key,
                value=value,
                group=default_config.get('group', 'general'),
                description=default_config.get('description'),
                is_encrypted=default_config.get('is_encrypted', False),
                updated_by=updated_by
            )
            db.add(setting)
        
        await db.commit()
        await db.refresh(setting)
        return setting
    
    async def get_settings_by_group(
        self,
        db: AsyncSession,
        group: str
    ) -> List[SystemSetting]:
        """获取分组下的所有设置"""
        if group in self.RETIRED_GROUPS:
            return []
        result = await db.execute(
            select(SystemSetting).where(
                SystemSetting.group == group,
                self.active_settings_clause(),
            )
        )
        return list(result.scalars().all())
    
    async def get_all_settings(
        self,
        db: AsyncSession,
        include_encrypted: bool = False
    ) -> Dict[str, Any]:
        """获取所有设置"""
        result = await db.execute(select(SystemSetting))
        settings_list = result.scalars().all()
        
        settings_dict = {}
        for setting in settings_list:
            if self.is_retired_key(setting.key):
                continue
            if setting.is_encrypted and not include_encrypted:
                settings_dict[setting.key] = '********'  # 隐藏加密值
            else:
                settings_dict[setting.key] = setting.value
        
        return settings_dict

    async def get_all_setting_records(self, db: AsyncSession) -> List[SystemSetting]:
        """获取所有设置记录"""
        result = await db.execute(
            select(SystemSetting)
            .where(self.active_settings_clause())
            .order_by(SystemSetting.group, SystemSetting.key)
        )
        return list(result.scalars().all())
    
# 全局设置服务实例
system_setting_service = SystemSettingService()
