from app.models.plugin_submission import PluginReviewComment, ReviewCommentSeverity
from app.schemas.plugin_submission import ReviewCounts


def summarize_review_comments(
    comments: list[PluginReviewComment],
) -> ReviewCounts:
    unresolved = [comment for comment in comments if not bool(comment.is_resolved)]
    counts = {severity: 0 for severity in ReviewCommentSeverity}
    for comment in unresolved:
        counts[comment.severity] += 1
    return ReviewCounts(
        critical=counts[ReviewCommentSeverity.CRITICAL],
        major=counts[ReviewCommentSeverity.MAJOR],
        minor=counts[ReviewCommentSeverity.MINOR],
        nitpick=counts[ReviewCommentSeverity.NITPICK],
        unresolved=len(unresolved),
    )
