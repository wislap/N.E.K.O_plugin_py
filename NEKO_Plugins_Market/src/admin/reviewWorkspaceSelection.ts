export function linkedReviewSubmissionId(value: string | null) {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

export function activeReviewSubmissionId(
  selectedId: number | null,
  listedIds: readonly number[],
) {
  return selectedId !== null && listedIds.includes(selectedId)
    ? selectedId
    : listedIds[0] ?? null;
}
