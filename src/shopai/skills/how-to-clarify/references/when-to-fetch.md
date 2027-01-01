# When to fetch saved preferences

Read once per run, before you ask, and only if a saved value could change which question you ask or make it smarter.

Fetch when:
- a colour, piece or style gap is open and a saved preference could sharpen the question;
- the message mentions the past, a like or a dislike ("like last time", "I hate frills"): use `recall_memories`.

Do not fetch when:
- the message already states the event and the outfit type and only a cheap gap is left;
- you have already read this run: never fetch twice.

An empty result (a guest, a new shopper) just means: ask.

Example: "something for a party" (event only). Outfit type is the heaviest gap and a saved `preferred_pieces` could help, so call `get_user_profile` once, then ask.
