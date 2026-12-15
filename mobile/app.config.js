/**
 * app.config.js — Capa dinámica sobre app.json.
 *
 * Inyecta en tiempo de build lo que NO debe vivir en git:
 *   - GOOGLE_MAPS_API_KEY: sin ella, <MapView> se renderiza GRIS en un APK
 *     standalone. En Expo Go funciona igual porque Expo presta su propia key,
 *     por eso el problema solo aparece al compilar el APK.
 *   - EXPO_PUBLIC_API_URL: se inlinea en el bundle; si falta, la app sale con
 *     baseURL vacía y todas las peticiones fallan en silencio.
 *
 * En local se leen de mobile/.env (gitignoreado). En EAS Build, de los `env` del
 * perfil en eas.json / los secretos del proyecto en expo.dev.
 *
 * No hace falta `require('dotenv')`: el propio Expo CLI (@expo/env) carga .env en
 * process.env antes de resolver esta config. Depender de dotenv era además un
 * riesgo real de build — el repo tiene yarn.lock, y si EAS usaba yarn en vez de
 * npm, dotenv no se instalaba y este archivo reventaba.
 */
const MAPS_KEY = process.env.GOOGLE_MAPS_API_KEY?.trim() ?? '';

module.exports = ({ config }) => {
  if (!MAPS_KEY) {
    console.warn(
      '[MINSA] GOOGLE_MAPS_API_KEY no definida — el mapa saldrá GRIS en el APK. ' +
        'Google Cloud > Maps SDK for Android > crear credencial, y ponla en mobile/.env'
    );
  }

  return {
    ...config,
    plugins: [
      ...(config.plugins ?? []),
      ['react-native-maps', { androidGoogleMapsApiKey: MAPS_KEY }],
    ],
    extra: {
      ...config.extra,
      // Se expone a la app para poder degradar el mapa elegantemente si falta.
      googleMapsConfigurado: Boolean(MAPS_KEY),
      // `eas init` escribe extra.eas.projectId en app.json. Solo se pisa si hay un
      // EAS_PROJECT_ID explícito en el entorno; si no, se respeta lo que haya.
      // (Antes esto ponía `eas: {projectId: undefined}` sin condición y borraba el
      // projectId que EAS acababa de escribir, rompiendo el build.)
      ...(process.env.EAS_PROJECT_ID
        ? { eas: { ...config.extra?.eas, projectId: process.env.EAS_PROJECT_ID } }
        : {}),
    },
  };
};
