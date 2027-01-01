---
name: how-to-clarify
description: How the Styling Clarifier decides what to read about a shopper, how to ask one good outfit question, and when a request is clear enough to pass on to planning. Use it whenever you judge a shopper's message.
---

# How to clarify

1. Judge the five categories (event, outfit_type, colors, silhouette, accessories) only from the shopper's own words, and quote them as evidence.
2. If something essential is missing, ask ONE plain question about the heaviest gap. If nothing essential is missing, leave the question empty.
3. Saved preferences are background. Never treat them as something the shopper said today.

Open a component with `load_clarification_reference` only when you need it:

- `when-to-fetch`: when reading saved preferences is worth it
- `what-to-fetch`: which things to read for which gap
- `how-to-ask`: how to word the question
- `good-enough`: when to stop asking and pass the request on

Read tools: `get_user_profile`, `recall_memories`, `lookup_category_terms`.
