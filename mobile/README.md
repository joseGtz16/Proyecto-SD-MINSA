# MINSA Alertas — App móvil (Expo / React Native)

App React Native para monitorear alertas de stock, simular escenarios y ver las
predicciones ML del pipeline MINSA. Se puede correr en desarrollo con **Expo Go**
o compilarse como **APK instalable** para presentar sin depender de la laptop.

La app **nunca** se conecta directamente a Redshift: consume la API Lambda
`minsa-mobile-api` a través de API Gateway.

---

## 📦 Generar el APK instalable (para la presentación)

El objetivo: tener la app **instalada en el celular**, funcionando sin Expo Go y
sin que la laptop esté encendida.

### Paso 0 — Requisitos (una sola vez)

**a) API key de Google Maps.** Sin ella el mapa de "Predicciones ML" sale **gris**
en el APK. En Expo Go funciona solo porque Expo presta su propia key; el problema
aparece únicamente al compilar.

1. [Google Cloud Console](https://console.cloud.google.com/) → crear un proyecto.
2. *APIs & Services* → *Library* → habilitar **Maps SDK for Android**.
3. *Credentials* → *Create credentials* → *API key*.
4. (Recomendado) Restringirla al package `pe.gob.minsa.alertas`.

**b) Cuenta de Expo** (gratis): [expo.dev/signup](https://expo.dev/signup).

### Paso 1 — Configurar las claves

En `mobile/.env` (gitignoreado, no se sube al repo):

```bash
EXPO_PUBLIC_API_URL=https://bdnryco19d.execute-api.us-east-1.amazonaws.com/prod
GOOGLE_MAPS_API_KEY=AIza...        # la que acabas de crear
```

### Paso 2 — Compilar en la nube (EAS Build)

En expo.dev, abre el proyecto `malcofdfisi-team/minsa-alertas` y añade
`GOOGLE_MAPS_API_KEY` en **Environment variables** para `preview` (APK) o
`production` (AAB). La configuración dinámica usa el plugin de react-native-maps.
Restringe la clave al SDK de Maps para Android, paquete `pe.gob.minsa.alertas`
y SHA-1 de la firma correspondiente. Expo Go usa su propia configuración.
El proyecto ya tiene un `extra.eas.projectId`. Verifica el acceso con tu cuenta.

```bash
cd mobile
npm ci
npm run typecheck
npx eas-cli login
npx eas-cli project:info
npx eas-cli build -p android --profile preview
```

**Gemini** se configura en el servidor. Para la API de AWS, guarda `GEMINI_API_KEY`
como secreto de Actions del repositorio y usa el flujo manual Deploy Infra desde
main después de revisar el plan. Terraform gestiona el secreto
`minsa/dw-credentials` y la variable de la Lambda `minsa-mobile-api`.
Para Streamlit y Docker local usa `GEMINI_API_KEY` en el `.env` de la raíz.
No incluyas esa clave en Expo ni en `EXPO_PUBLIC_*`.

Las cuatro lecturas GET son públicas. Para enviar correo desde la app configura
la variable de Actions `MOBILE_ALERT_JWT_JSON` con `issuer`, `audience` y `scope`
del proveedor de identidad. Consulta [la guía de despliegue](../docs/GITHUB_ACTIONS_CONFIG.md).
Se introduce el token de acceso en la pantalla del simulador, únicamente con
HTTPS. Se borra tras el intento. Sin proveedor, la ruta de correo requiere
firma AWS IAM y el cliente móvil no puede enviar correo. No hay credenciales
AWS en la app. El despliegue de la nube privada usa su propio flujo WebSocket.

El envío de correo nunca se reintenta automáticamente. Las lecturas reintentan
una sola vez ante un timeout o HTTP 502, 503 o 504.

### Paso 3 — Instalar en el celular

1. Abre esa URL **desde el navegador del celular** (o escanea el QR que muestra EAS).
2. Descarga el `.apk`.
3. Android pedirá permitir *"Instalar apps de fuentes desconocidas"* → acepta.
4. Instala. Queda como una app normal, con icono y splash propios.

**Verifícalo así:** pon el celular en **modo avión** y ábrela. Debe arrancar y
mostrar el splash rojo con el logo. (Los datos sí necesitan red — pero la app ya
no depende de tu laptop para existir.)

---

## 🛠 Desarrollo local (Expo Go)

```bash
cd mobile
yarn install
npx expo start          # escanea el QR con Expo Go
```

El celular y la PC deben estar en la misma red Wi-Fi. Si no, `npx expo start --tunnel`.

---

## 🎨 Branding

Los iconos y el splash se generan con
[`assets/generate_assets.py`](assets/generate_assets.py):

```bash
python mobile/assets/generate_assets.py
```

Produce `icon.png`, `adaptive-icon.png`, `splash.png`, `notification-icon.png` y
`favicon.png` con la paleta institucional (rojo `#D32F2F`) y un motivo propio de
gota + cruz sanitaria.

> Es una marca **original**, no el emblema oficial del Ministerio de Salud.
> Reproducir la insignia oficial en un APK instalable sería suplantación de
> identidad institucional. Si el proyecto llegara a ser oficial, el logo real
> tendría que venir del MINSA por el canal correspondiente.

---

## Pantallas

| Pantalla | Qué hace |
|---|---|
| **Alertas** | EESS críticos (cobertura < umbral o anomalía) con semáforo. Muestra el **conteo real** (`COUNT(*)`) y aclara cuántos se listan. |
| **Simulador** | Departamento + sliders → `GET /simular`. EESS en crisis + recomendación de Gemini. Botón para enviar alerta por email (SES). |
| **Predicciones** | Tabs Anemia / Cobertura / Anomalías (`GET /predicciones/{modelo}`) + vista de mapa. Filtros por periodo y departamento. |

## Estructura

| Archivo | Qué es |
|---|---|
| `App.tsx` | Navegación (bottom tabs) y tema Paper |
| `app.json` | Manifiesto estático de Expo (iconos, splash, package) |
| `app.config.js` | Capa dinámica: inyecta `GOOGLE_MAPS_API_KEY` en build-time |
| `eas.json` | Perfiles de EAS Build (`preview` → APK, `production` → AAB) |
| `screens/` | Las 3 pantallas |
| `lib/api.ts` | Cliente axios de la API |
| `assets/` | Iconos y splash (generados) |

## Notificaciones push locales

Tras una simulación con EESS críticos, la app dispara una notificación **local**
con `expo-notifications`. No requiere servidor de push ni FCM/APNs. Necesita
dispositivo físico (no emulador).

## Solución de problemas

- **El mapa sale gris en el APK** → falta `GOOGLE_MAPS_API_KEY`. La app lo detecta
  y muestra un aviso en vez del mapa roto.
- **Timeout en la primera llamada** → Redshift Serverless estaba pausado y tarda
  unos segundos en reanudarse. Reintenta con "Actualizar".
- **Todas las peticiones fallan en el APK** → `EXPO_PUBLIC_API_URL` se inlinea en
  tiempo de compilación; si faltaba al compilar, hay que recompilar.
- **Listas vacías en Predicciones** → corre `minsa_ml_train_dag` y luego
  `minsa_ml_infer_dag` desde la UI de Airflow.
