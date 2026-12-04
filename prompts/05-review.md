# Phase 7: The review loop with the user

The user will now go through the slides and give corrections, often casually and by slide number ("slide 10: the
text isn't visible", "the character is cropped wrong", "the percentages overlap", "remove that disclaimer").

## How to handle a round of feedback
1. **List every item** as a separate fix before touching code, so none gets lost. A slide number refers to the
   1-based position in the story; check it against `slides.json`.
2. **Find the root cause, not the symptom:**

   | Symptom | Usual cause | Fix |
   |---|---|---|
   | Text not visible | Light ink on a light or busy background | Darker ink, a solid or translucent panel behind the text, a halo |
   | Character crop shows a neighbour's foot | Sheet sliced in equal thirds | Measure the figure columns from the PNG alpha channel, then crop per pose; if poses overlap, use another pose |
   | Overlay or glitch looks broken | A decorative pseudo-element duplicates the text | Remove it rather than tune it |
   | Chart labels collide | All labels on one side | Put labels above the upper series and below the lower one, decided per point |
   | Things stuck in the middle | A layout with fixed radii, or an entrance animation on the transform | Pack across the whole panel; animate opacity, not transform, on SVG groups with a translate |
   | Bottom of a card cut off | Fixed width with an aspect ratio taller than the slide | Size from height: `height: min(88cqh, …)`, with flexible inner parts |
   | Disclaimer feels unnecessary | Over-hedging on a playful slide | Remove the sticker; keep the caveat in the "How we counted" panel |

3. **Recheck everywhere.** Fix, then re-screenshot **that slide in every format**: mobile, desktop, and the story,
   portrait and square exports. A fix for one aspect ratio often breaks another. Look at every image.
4. **Re-run checks.** Run `validate_slides.py`, and `check_bundle.py` after building.
5. **Report back per item**: what changed and how it was verified. Also report anything else you fixed while you
   were there.

Keep each round small and visual. The user is judging pictures, not diffs.
