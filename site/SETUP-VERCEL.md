# Put the briefing website on Vercel

This needs the podcast's private GitHub repository and its Drive-to-GitHub bridge (Steps 1 and 4 of SETUP-CLOUD.md in podcast-app.zip). The Telegram steps aren't needed for the website.

## Step 1. Add the site to the repository (3 minutes)

1. Unzip `briefing-site.zip`.
2. In the repository on github.com, choose **Add file > Upload files**.
3. Drag in `vercel.json` and the `site` folder, and commit to `main`.

## Step 2. Connect it to Vercel (5 minutes)

Claude can do this step for you once you say yes, using the Vercel connection in Claude Duet. To do it yourself:

1. On vercel.com, choose **Add New > Project**.
2. Under **Import Git Repository**, choose **Install** or **Adjust GitHub App Permissions**. Pick **Only select repositories**, choose `briefing-podcast`, and save.
3. Import `briefing-podcast`. Leave **Framework Preset** as **Other**. The build settings come from `vercel.json`.
4. Leave **Settings > Deployment Protection** as Vercel sets it (**Standard Protection**). The main address stays public, and only test builds need a Vercel sign-in. To make it private later, pick **All Deployments** there.
5. Choose **Deploy**. The site appears at an address like `briefing-podcast.vercel.app`.

## Step 3. Open it on your phone

1. Open the site's address. No sign-in is needed.
2. In Safari, tap **Share > Add to Home Screen**. In Chrome on Android, tap **⋮ > Add to Home screen**.

## Public or private

| | Who can read it | Cost |
|---|---|---|
| **Private, Vercel sign-in** | Only you, after signing in to Vercel | Free on the Hobby plan |
| **Private, password** | Anyone with the password | Pro plan: $20 a month, plus $20 a month for password protection |
| **Public** | Anyone with the address | Free |

Each briefing opens with a greeting to you by name, so a public site shows your name and your daily reading. The address isn't listed by search engines, but anyone who has it can read it.

## When something looks wrong

- **No new day on the site:** check that the day's text file is in `scripts/` in the repository. If it isn't, the bridge didn't copy it. Its log is in Apps Script under **Executions**.
- **The file is there but the site didn't change:** open the project's **Deployments** tab on Vercel and read the latest build's log.
- **An area shows as "More":** the routine used a heading the site doesn't know. It still shows, just under its own name.
