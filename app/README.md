# MyBooks Web App

The frontend is a Vue 3, Nuxt 4, and Vuetify 4 single-page application. Node.js
24.15.0 or newer and npm are required.

```bash
npm ci
npm run dev
npm run lint
npm run test:e2e
npm run build-spa
```

The SPA build is written to `.output/public/`. The Docker image copies these
files to `/var/www/mybooks/app/dist/` for static hosting. On a new machine, install the Playwright browser once with
`npx playwright install chromium`.
