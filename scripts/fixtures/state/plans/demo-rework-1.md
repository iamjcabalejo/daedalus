# Demo rework 1

<!-- daedalus:contract:workflow -->
- **Type:** feature
- **Tier:** standard
- **Security:** none
<!-- /daedalus:contract:workflow -->

<!-- daedalus:contract:ac -->
- **AC-1.** Rework the store bug
<!-- /daedalus:contract:ac -->

<!-- daedalus:contract:tasks layer=lib roots=. packs=python -->
- [ ] **T1** Fix the store
  - files: `lib/runtime.py`
  - ac: AC-1
<!-- /daedalus:contract:tasks -->

<!-- daedalus:contract:files -->
**Modify**
- `lib/runtime.py`
<!-- /daedalus:contract:files -->

<!-- daedalus:contract:manual_qa -->
- **Applicable:** no — no UI
<!-- /daedalus:contract:manual_qa -->
