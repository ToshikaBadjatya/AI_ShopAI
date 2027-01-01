# What to fetch

Fetch what matches the gap, and nothing else.

- Colours gap: `colors_that_work`, `colors_to_avoid`, `color_season`, `undertone` from `get_user_profile`.
- Outfit-type gap: `preferred_pieces`, `preferred_styles`; and `recall_memories` with type `suggestions_rejected`.
- Silhouette gap: `body_type`, `preferred_styles`.
- Event and accessories gaps: fetch nothing.

Never fetch gender, sizes or location to word a question.

A saved value goes in `suggestion` ("you usually like linen, still?"). It is never a finding's evidence and never makes a category "stated".

Example: colours missing, saved `colors_to_avoid` is yellow. Ask "Any colours you love, or want to avoid?" and put "you usually avoid yellow, still?" in `suggestion`.
