"""Market authorization projection.

权限目录、角色和成员授权全部由 Auth Domain 管理。Market 只暴露当前登录
用户已经解析完成的权限，供自己的管理后台决定导航和操作可见性。
"""

from fastapi import APIRouter, Depends

from app.core.security import get_current_user
from app.models.user import User
from app.schemas.permission import UserPermissionsResponse


router = APIRouter(prefix="/permissions", tags=["permissions"])


@router.get("/users/me", response_model=UserPermissionsResponse)
async def get_my_permissions(
    current_user: User = Depends(get_current_user),
):
    return {
        "user_id": current_user.id,
        "username": current_user.username,
        "is_admin": False,
        "is_super_admin": False,
        "level": 0,
        "permissions": sorted(current_user.get_all_permissions()),
        "groups": current_user.authorization_roles,
        "roles": [],
    }
