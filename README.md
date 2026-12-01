# Cosmic English Learning

A responsive, space-inspired English learning website with small activities for six core skills.

## What's included

- Listening lab with browser text-to-speech
- Reading passage and comprehension check
- Vocabulary flashcards
- Present simple grammar guide and quiz
- Speaking prompt generator
- Writing area with a local word counter
- Search, mobile navigation, and light/dark theme
- Curated external learning resources

## Google Sites recovery mirror

The first version of the recovery crawler lives in [`mirror-engine/`](mirror-engine/README.md). It scans the published Google Sites URL, copies pages and publicly served assets, rewrites internal navigation, and keeps a local history of changed HTML pages.

To deploy the mirror on Render, use the repository's root `render.yaml` Blueprint. The mirror stores its downloaded files on a persistent disk and checks the source every 60 seconds.

This is a best-effort public-site recovery tool: it cannot restore deleted content, private files, unpublished drafts, or material Google no longer serves. Some dynamic Google Sites widgets and third-party embeds may still rely on their original providers.

## Run the static website locally

Open `index.html` in a browser. No build step or package installation is required.

## Deploy the static website with GitHub Pages

The workflow in `.github/workflows/pages.yml` publishes the static site from the `main` branch. In the repository, set **Settings → Pages → Build and deployment → Source** to **GitHub Actions** if it is not already selected.

## Content note

The original Google Sites page remains linked in the About section. Its existing lesson content should be reviewed and migrated into this site before treating the refreshed starter experience as a full content replacement.

Original site: https://sites.google.com/view/cosmicenglishlearning/
