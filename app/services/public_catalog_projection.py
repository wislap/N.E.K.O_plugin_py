"""Loading options for public catalog list projections.

The public list schema still exposes rating summaries, but it does not need
reviewer metadata, notes, or timestamps unrelated to the card. Keep this
loading policy separate from detail queries so the response contract remains
unchanged while list queries read fewer columns.
"""

from sqlalchemy.orm import selectinload

from app.models.plugin import Plugin
from app.models.plugin_rating import PluginRating


def public_catalog_ratings_option():
    return selectinload(Plugin.ratings).load_only(
        PluginRating.plugin_id,
        PluginRating.rating_type,
        PluginRating.functionality,
        PluginRating.security,
        PluginRating.documentation,
        PluginRating.rated_at,
    )
