# Plan

Create a structured implementation plan for: $ARGUMENTS

## Instructions

Produce a 5-section plan. Do NOT start implementing until the user explicitly approves.

### Section 1: Requirements
- What exactly needs to be built or changed
- Acceptance criteria (how do we know it's done)
- Out of scope (what we're NOT doing)

### Section 2: Architecture
- Key components and how they interact
- Data flow (input → processing → output)
- External dependencies or services involved
- File paths that will be created or modified

### Section 3: Implementation Phases
Break into ordered phases. Each phase should be independently testable.

For each phase:
- **Phase N: [Name]**
  - Files: `path/to/file.py` (create | modify)
  - Changes: what specifically changes
  - Dependencies: what must exist first
  - Estimated complexity: low / medium / high

### Section 4: Testing Strategy
- How to verify each phase works
- Edge cases to cover
- Integration points to validate

### Section 5: Risks & Mitigations
- What could go wrong
- Fallback approaches
- Security considerations

## After presenting the plan:

Ask: "Approve this plan to begin implementation, or request changes?"

Do NOT write any code until the user says to proceed. If the user requests changes, revise the plan and ask again.
