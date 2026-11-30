# Narrator: <NAME or ROLE>

Copy this file to `02_references/voice/narrator.md` for a narrated film, at stage 2. Pick the point of view and format with `narration-styles.md` in the director skill's `references/` folder first. `story-shorts narrate` reads the voice from this file only, even when the narrator is also a character.

## Narration choice
- **Point of view:** first person (protagonist) / first person (witness) / second person / third person limited / third person omniscient
- **Format:** storybook · character voice-over · inner monologue · nature documentary · letter or diary · rhyming verse · storytime
- **Narration voice:** atmospheric / essential
- **Tense:** past ("She ran") / present ("She runs")
- **Who is speaking, and when:** e.g. "the heroine, now older, remembering that night"

## Locked voice
`story-shorts narrate` sends this quoted paragraph to Gemini TTS as the style of every line, with a line's `delivery` added after a semicolon. Describe how the voice sounds; never put words to be spoken in it. Leave the voice's name out: it goes in `01_story/narration.json`, picked by ear from the auditions at stage 4. `narrate` stops while a `<placeholder>` is left. Lock it before stage 4: a changed paragraph re-records nothing by itself, and every line then needs a paid re-record with `story-shorts narrate --force`.

> <off-screen narrator; age range; gender or "gender-neutral"; accent; timbre (warm, husky, bright); energy; pace>

## Delivery rules
For writing each line's `delivery` in `narration.json`.

- **Pace:** __ words per second (storybook ≈ 2, conversational ≈ 2.5, storytime ≈ 3)
- **Pauses:** (e.g. half a second before each turn in the story)
- **Never:** (e.g. no sing-song, no announcer voice, no laughing through lines)
