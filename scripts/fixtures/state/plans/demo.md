# Demo

<!-- daedalus:contract:workflow -->
- **Type:** feature
- **Tier:** standard
- **Security:** none
<!-- /daedalus:contract:workflow -->

<!-- daedalus:contract:ac -->
- **AC-1.** Store works
- **AC-2.** Journal works
<!-- /daedalus:contract:ac -->

<!-- daedalus:contract:tasks layer=lib roots=. packs=python -->
- [ ] **T1** Build runtime
  - files: `lib/runtime.py`
  - ac: AC-1, AC-2
<!-- /daedalus:contract:tasks -->

<!-- daedalus:contract:files -->
**Create**
- `lib/runtime.py`
<!-- /daedalus:contract:files -->

<!-- daedalus:contract:manual_qa -->
- **Applicable:** no — no UI
<!-- /daedalus:contract:manual_qa -->
