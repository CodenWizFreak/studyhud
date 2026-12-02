# Push StudyHUD to GitHub (quick steps)

Account: **CodenWizFreak** · Repo: **studyhud**

## 1. Pre-flight leak check (30 seconds)

```bash
cd studyhud
grep -rniE "api[_-]?key|secret|token|password|ghp_|sk-" . --exclude-dir=.git   # expect: nothing
git status --short | grep -E "\.deb|\.db|\.env"                                  # expect: nothing
```

## 2. Create the empty repo on GitHub

github.com → **New repository** → name `studyhud` → Public → **do NOT** tick README / .gitignore / license (they already exist locally) → Create.

## 3. Push

```bash
cd studyhud
git init -b main
git config user.name  "CodenWizFreak"
git config user.email "<ID>+CodenWizFreak@users.noreply.github.com"   # GitHub → Settings → Emails → "Keep my email private" shows yours
git add .
git status            # review the list once: no .deb, no .db, no .env
git commit -m "StudyHUD 1.3.0: initial public release"
git remote add origin https://github.com/CodenWizFreak/studyhud.git
git push -u origin main
```

Use SSH instead if you prefer: `git@github.com:CodenWizFreak/studyhud.git`.

## 4. Publish the .deb via Releases (not in git)

```bash
./build_deb.sh        # creates studyhud_1.3.0_all.deb
git tag v1.3.0 && git push origin v1.3.0
```

GitHub → **Releases → Draft a new release** → pick tag `v1.3.0` → attach `studyhud_1.3.0_all.deb` → Publish.

## 5. Safety habits

- Keep **Keep my email private** + **Block command line pushes that expose my email** ON in GitHub → Settings → Emails.
- Never commit `.env`, keys or `*.db` (already in `.gitignore`).
- Turn on **Settings → Code security → Secret scanning / Push protection** for the repo.
- If a secret ever gets committed: revoke it first, then clean history. Deleting the file in a new commit is not enough.
