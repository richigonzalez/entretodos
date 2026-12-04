# Cómo contribuir

## Ramas

| Rama | Para qué | Despliega a |
| --- | --- | --- |
| `main` | Lo que está en producción. Solo recibe PRs de `release/*` y `hotfix/*`. | Producción (cobros reales) |
| `develop` | Integración. Recibe los PRs de trabajo. | Staging (cobros simulados) |
| `{iniciales}/{tipo}/{slug}` | Tu trabajo, siempre desde `develop`. | Nada: solo CI |
| `release/vX.Y.Z` | Un release, cortado de `develop`. | Nada: solo CI |
| `hotfix/{slug}` | Arreglo urgente, cortado de `main`. | Nada: solo CI |

`{iniciales}` son tus dos iniciales en minúscula (Ricardo González → `rg`). `{tipo}` es uno de
`feature`, `fix`, `devops`, `chore`, `docs`, `refactor`, `test` o `perf`. `{slug}` va en minúsculas
con guiones. Ejemplos: `rg/feature/recordatorio-whatsapp`, `rg/fix/qr-vencido`, `rg/devops/staging`.

CI rechaza el PR si el nombre de la rama o la rama destino no siguen estas reglas.

## Trabajo diario

```bash
git switch develop && git pull
git switch -c rg/feature/mi-cambio
# ... cambios + pruebas ...
uv run ruff check . && uv run ruff format --check . && uv run pytest
git push -u origin rg/feature/mi-cambio
gh pr create --base develop --fill
```

Al hacer merge (squash) a `develop`, Vercel despliega staging en
https://entretodos-staging.vercel.app. Ahí los cobros son simulados: usa «Simular pago» para probar
de punta a punta sin mover dinero.

## Release a producción

```bash
git switch develop && git pull
git switch -c release/v1.2.0
# sube "version" en pyproject.toml y corre `uv lock`
git commit -am "Release v1.2.0" && git push -u origin release/v1.2.0
gh pr create --base main --title "Release v1.2.0" --body "Cambios desde v1.1.0: ..."
```

1. Revisa en staging lo que entra en el release.
2. Haz merge del PR a `main` con **merge commit** (no squash) para que `main` y `develop` compartan historia.
3. Vercel despliega producción: corre las migraciones, no toca los datos demo y cobra con pey.
4. Etiqueta el release: `git tag v1.2.0 origin/main && git push origin v1.2.0`.
5. Si el release tuvo commits propios (como el cambio de versión), regrésalos a `develop` con un PR de
   `release/v1.2.0` a `develop`.

## Hotfix

Rama `hotfix/{slug}` desde `main`, PR a `main` (merge commit) y luego el mismo PR hacia `develop`.

## Migraciones

Producción corre `migrate` en el build, antes de que el código nuevo reciba tráfico, y el código
anterior sigue sirviendo mientras tanto. Haz migraciones compatibles con la versión anterior: agrega
columnas con valor por defecto o nulas, y borra columnas en un release posterior al que deja de usarlas.

## Secretos

Nunca en el repositorio. Las variables viven en Vercel, separadas por ambiente (ver README). Para
probar localmente copia `.env.example`.
