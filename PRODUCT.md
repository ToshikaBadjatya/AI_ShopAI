# ShopAI: Product Brief

This describes the target product. See [ARCHITECTURE.md](ARCHITECTURE.md) for how it is built and [README.md](README.md) for the research behind it.

## Problem

Women often spend a lot of time and money on outfit decisions: decision fatigue, endless market options, little personalisation, regretted purchases and clothes that rarely get reused.

**Goal:** an everyday AI assistant that reliably meets shopping needs.
**Longer term:** a marketplace of its own, where users place and track orders.

## Personas

| Persona | Profile | What they need |
|---|---|---|
| Anjali | 38, housewife | Confidence about what suits an occasion |
| Riya | 20, student | Trend-led ideas to experiment with |
| Aisha | 22, influencer | Carefully curated looks |
| Nandani | 32, working professional | Crisp office styling, fast |

## Use cases

### 1. Occasion and experimental styling (V0)

*"Office client meeting, professional, not too revealing, avoid blue."*

1. ShopAI asks what it still needs to know, and considers weather, past purchases and social trends.
2. It shows the top 4 options and asks what is not working in a near miss.
3. On selection, it previews the outfit on an AI-rendered model, or on the user's own photo if nothing works and they agree.
4. Optionally it rates the outfit, suggests improvements, or shares it with a friend for feedback.

It serves three kinds of user: the confident but risk-averse, the trend experimenter, and the unsure beginner, for whom it builds a style profile first and explains why each look works.

### 2. Daily styling and wardrobe (V1)

*"Plan an outfit for today's office."*

- The user photographs clothes they own, and ShopAI records each item.
- It learns daily routines and can suggest an outfit on a schedule or on request.
- It checks what was worn recently and offers wardrobe-only and wardrobe-plus-buy options.

### 3. Marketplace discovery (V2)

*"Find me heels to go with this, under ₹2,000."*

- Offers to search when a suggested piece is not in the wardrobe.
- Asks about budget, compares options and returns the top 5 links.
- Flags platforms with a history of high return rates and confirms before including them.

### 4. Outfit visualization (V0)

*"Show me how this would look."*

Renders a recommended outfit with the user's body type and skin tone in mind.

## Workflows

### 1. Styling journey

```mermaid
flowchart TD
    Start["Default info and first prompt:<br/>location, weather, requirements"] --> Data{"Data available?<br/>body type, skin tone,<br/>preferences, past interactions"}
    Data -->|No| Ask["Ask questions: nationality, styling preference,<br/>2-3 things that do not work,<br/>body type, skin tone, height"]
    Ask --> Upload["Optional image upload:<br/>ask consent, infer body and colouring"]
    Upload -->|Data collected| Top4
    Data -->|Yes| Top4["Show top 4 options"]
    Top4 --> Select["User selects 1 option"]
    Select --> Good{"Does this look good?"}
    Good -->|Yes| Preview
    Good -->|No| Rate["Rate with fashion guardrails:<br/>body type fit, rating 1-5,<br/>recommended changes"]
    Rate --> Now{"Looks good now?"}
    Now -->|Accept changes| Preview
    Now -->|Revert to previous plan| Preview
    Preview["Generate preview from body type description<br/>or model definitions, plus user image if available"] --> Excl{"Is the generation<br/>user-specific?"}
    Excl -->|General| About["Ask about the user: nationality,<br/>core style, body type, skin colour"]
    Excl -->|Specific| Continue["Continue journey:<br/>enough context for personal picks"]
    About --> Nothing{"Nothing selected?<br/>Ask what is not working:<br/>colours, silhouettes, pieces"}
    Continue --> Nothing
    Nothing -->|Success| Ready(["Outfit ready, preview delivered"])
    Nothing -->|No match| Fail["Update info from feedback.<br/>After 3 failed top 4s,<br/>suggest a reference style"]
    Fail --> Ref["Reference style option: ask for a person<br/>or style name, derive data, continue"]
    Ref -->|New styling session| Start
```

### 2. Reference style and social validation

```mermaid
flowchart TD
    Has{"Do you have style references?<br/>A person or account you like"}
    Has -->|Yes| Find["Search Instagram and Pinterest<br/>for that person's top looks"]
    Find --> Show["Show top looks, with a match guide<br/>if user data is available"]
    Has -->|No| Inspo["Ask about inspiration:<br/>what look or aesthetic do you like?"]
    Inspo --> Process["Process the response.<br/>If vague, ask clarifying questions"]
    Process --> Enough{"Enough context now?"}
    Enough -->|No, ask more| Process
    Enough -->|Yes| Recommend["Recommend 4-5 outfits in the reference style,<br/>including current trends"]
    Show --> Recommend
    Recommend --> Pick["User picks 1"]
    Pick --> Good{"Does this look good?"}
    Good -->|No| Iterate["Show 4-5 new options<br/>in the reference style"]
    Iterate --> Pick
    Good -->|Yes| Main["Continue with the main styling journey"]
    Main --> Want{"Optional: ask friends, or check whether<br/>someone on your social media wore this?"}
    Want -->|Yes| Perm["Request permission to access social<br/>accounts or share with friends"]
    Perm --> Granted{"Permission granted?"}
    Granted -->|Yes| Scrape["Search Instagram and friends' feeds<br/>for similar outfits"]
    Granted -->|No| Alt["Ask for a profile username<br/>for manual lookup"]
    Scrape --> Done(["Outfit plus validation:<br/>ready to preview or purchase"])
    Alt --> Done
```

Friends' feedback and past wears give the user a confidence signal.

### 3. Skill building: discovering a user attribute

A reusable process for any attribute, such as skin tone, body type, lifestyle, budget or style.

```mermaid
flowchart TD
    Q["Layer 0: ask the attribute question"]
    Q -->|Knows| Explicit["1A. Explicit input:<br/>text, buttons, sliders, dropdown, rating"]
    Q -->|Unsure| Infer["1B. Inferred input:<br/>image, test or quiz"]
    Explicit --> Confirm["2. Validate and confirm,<br/>allow override"]
    Infer --> Confirm
    Confirm --> Science["3. Show references and science:<br/>where it comes from, who it applies to"]
    Science --> Visual["4. Visualize with examples"]
    Visual --> Iterate["5. Optional: explore variations"]
    Iterate -->|See other options| Visual
    Iterate --> Guide["6. Generate profile guide:<br/>what works, what does not, key insights"]
    Guide --> Full["7. Preview full profile"]
    Full --> Happy{"8. Happy with this profile?"}
    Happy -->|Yes| Save(["Save to profile,<br/>use in all future recommendations"])
    Happy -->|No| Adjust["Adjust or re-evaluate,<br/>or get professional help"]
    Adjust -->|Generate new profile| Guide
```
