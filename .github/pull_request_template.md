## Qué cambia

<!-- Una o dos frases: qué hace este cambio y por qué. -->

## Cómo probarlo

<!-- Pasos en staging (https://entretodos-staging.vercel.app) o comandos locales. -->

## Revisión

- [ ] La rama se llama `{iniciales}/{feature|fix|devops|chore|docs|refactor|test|perf}/{slug}` y apunta a `develop` (o es `release/vX.Y.Z` / `hotfix/{slug}` hacia `main`).
- [ ] Pruebas nuevas o actualizadas para lo que cambió.
- [ ] Si toca dinero (cobros, pagos, webhooks): probado en staging con «Simular pago».
- [ ] Si agrega una variable de entorno: está en `.env.example`, en el README y en Vercel para Production y Preview.
- [ ] Si agrega una migración: es compatible con el código que sigue en producción hasta el release.
