import pytest
from sqlalchemy import event, inspect

from app.models import PluginRating
from app.schemas.plugin import PublicCatalogPluginList
from app.services.plugin_service import PluginService
from tests.conftest import create_test_user

pytestmark = pytest.mark.asyncio


async def test_public_catalog_loads_only_rating_summary_columns(
    db_session,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "projection_author",
        "projection-author@example.com",
    )
    plugin = await make_plugin(author=author, slug="projection-plugin")
    db_session.add(PluginRating(
        plugin_id=plugin.id,
        rating_type="ai",
        functionality="A",
        security="B",
        documentation="C",
        notes="internal review notes must not be loaded for a card",
        reviewer_id=None,
    ))
    await db_session.commit()
    db_session.expunge_all()

    [projected] = await PluginService.get_popular_plugins(db_session, limit=1)
    [rating] = projected.ratings
    unloaded = inspect(rating).unloaded

    assert "notes" in unloaded
    assert "reviewer_id" in unloaded
    assert rating.rating_type == "ai"
    assert rating.functionality.value == "A"
    assert rating.security.value == "B"
    assert rating.documentation.value == "C"


async def test_public_catalog_serialization_does_not_add_queries_per_plugin(
    db_session,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "query_count_author",
        "query-count-author@example.com",
    )
    for index in range(8):
        await make_plugin(
            author=author,
            slug=f"query-count-{index}",
            name=f"Query Count {index}",
        )
    db_session.expunge_all()

    statements: list[str] = []
    sync_engine = db_session.get_bind()

    def count_statement(*args):
        statements.append(args[2])

    event.listen(sync_engine, "before_cursor_execute", count_statement)
    try:
        plugins = await PluginService.get_popular_plugins(db_session, limit=8)
        for plugin in plugins:
            plugin.__dict__["projected_author"] = None
            plugin.__dict__["latest_version"] = None
            PublicCatalogPluginList.model_validate(plugin)
    finally:
        event.remove(sync_engine, "before_cursor_execute", count_statement)

    assert len(plugins) == 8
    assert len(statements) == 3
