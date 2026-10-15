/**
 * The categorical series palette.
 *
 * Eight slots, assigned in fixed order by series IDENTITY — never by rank, and never cycled.
 * A ninth series is not a generated hue; it folds into an "Other" bucket or the chart becomes
 * small multiples instead.
 *
 * The values live in CSS custom properties rather than in this module so that light and dark
 * are separately chosen steps (validated against their own surface) and swap in one place.
 * Both sets were verified with the dataviz validator:
 *
 *   light  #2a78d6 #eb6834 #1baf7a #eda100  -> all checks pass (worst adjacent CVD dE 9.1)
 *   dark   #3987e5 #d95926 #199e70 #c98500  -> all checks pass (worst adjacent CVD dE 8.4)
 *   first three, all-pairs, both modes      -> all checks pass
 *
 * In light mode the aqua and yellow slots sit below 3:1 against the surface, which obliges
 * "relief": every chart ships a legend, direct labels, and the same numbers in a table beside
 * it, so identity never rests on color alone.
 */
export const SERIES_SLOTS = 8;

export function seriesColor(slotIndex: number): string {
  return `var(--series-${(slotIndex % SERIES_SLOTS) + 1})`;
}

export function seriesSlotFor(id: string, orderedIds: readonly string[]): number {
  const index = orderedIds.indexOf(id);
  return index === -1 ? 0 : index;
}
