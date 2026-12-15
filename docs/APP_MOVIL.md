# 📱 Aplicación Móvil MINSA — Documentación técnica

App para ejecutivos médicos y logísticos en campo. Muestra las alertas y
predicciones del pipeline de ML en el celular, con un semáforo rojo/amarillo/verde
sobre cada establecimiento.

> Guía rápida para **compilar el APK e instalarlo** en el celular: [`mobile/README.md`](../mobile/README.md).
> Este documento es la referencia técnica completa: arquitectura, pantallas,
> contrato de la API y decisiones de diseño.

---

## 1. Stack y principio de diseño

| | |
|---|---|
| Framework | **React Native + Expo** (managed workflow), TypeScript |
| Navegación | `@react-navigation/bottom-tabs` (3 pestañas) |
| UI | `react-native-paper` (Material Design 3) |
| Mapas | `react-native-maps` (Google Maps en Android) |
| HTTP | `axios` |
| Notificaciones | `expo-notifications` (push **locales**, sin FCM/APNs) |
| Build | **EAS Build** (nube de Expo) → APK |

**Principio no negociable:** la app **NUNCA se conecta directamente a Redshift**.
Todo pasa por la API Lambda (`minsa-mobile-api`) vía API Gateway. Esto mantiene las
credenciales del DWH fuera del dispositivo y desacopla la app del esquema de la base.

```
App (Expo)  ──HTTPS──►  API Gateway  ──►  Lambda mobile_api  ──►  Redshift (pred_*)
```

---

## 2. Estructura del código

```
mobile/
├── App.tsx                      # Navegación (bottom tabs) + tema Paper (rojo MINSA)
├── app.json                     # Manifiesto estático de Expo (iconos, splash, package)
├── app.config.js                # Capa dinámica: inyecta GOOGLE_MAPS_API_KEY en build-time
├── eas.json                     # Perfiles de EAS Build (preview→APK, production→AAB)
├── screens/
│   ├── AlertasScreen.tsx        # Pestaña 1 — alertas agrupadas por establecimiento
│   ├── SimuladorScreen.tsx      # Pestaña 2 — simulador de escenarios
│   └── PrediccionesScreen.tsx   # Pestaña 3 — predicciones ML + mapa
├── lib/
│   ├── api.ts                   # Cliente axios (5 endpoints)
│   ├── types.ts                 # Tipos TypeScript del contrato de la API
│   ├── departamentos.ts         # Los 25 departamentos del Perú (constante)
│   └── notifications.ts         # Push locales (expo-notifications)
└── assets/                      # Iconos y splash (generados por generate_assets.py)
```

---

## 3. Las tres pantallas

### 🚨 Alertas (`AlertasScreen.tsx`)

**Una tarjeta = un establecimiento.** Al tocarla se despliegan los medicamentos en
riesgo de desabastecimiento, cada uno con su **% de riesgo** y la cobertura actual.

- **KPIs superiores:** establecimientos afectados · medicamentos en riesgo · anomalías.
- **Filtro** por departamento (solo los que tienen alertas).
- Ordena por urgencia (mayor riesgo primero).

> **Por qué agrupado:** En una lista plana, el mismo establecimiento
> aparecería repetido múltiples veces (una por medicamento crítico), dificultando la lectura
> e inflando los contadores de establecimientos en crisis. Agrupar permite una
> vista consolidada y accionable. Ver la sección 6.

### 🎛️ Simulador (`SimuladorScreen.tsx`)

Selector de departamento + dos sliders:
- **Reducción de stock** (0-100%)
- **Incremento de anemia severa** (0-200%)

Llama a `GET /simular`, que proyecta cuántos EESS entrarían en zona crítica y pide
una **recomendación a Gemini**. Si el escenario produce EESS críticos:
1. Dispara una **notificación push local** (sin servidor de push).
2. Botón para **enviar la alerta por email** (`POST /simular/alerta` → SES).

### 📊 Predicciones ML (`PrediccionesScreen.tsx`)

Tres modelos en pestañas segmentadas — **Anemia · Cobertura · Anomalías** — con
filtros de **periodo** y **departamento**, y un toggle **"Vista de Mapa"**.

| Pestaña | Qué muestra |
|---|---|
| Anemia | Nivel de riesgo (Alto/Medio/Bajo) + % de probabilidad |
| Cobertura | **% de riesgo de desabastecimiento** + cobertura actual como contexto |
| Anomalías | Score de anomalía por medicamento |

El **mapa** ubica cada establecimiento con un pin rojo (crítico) o verde (ok). Solo
aparecen los EESS con coordenadas en `dim_establecimiento`.

---

## 4. Contrato de la API

Base URL en `mobile/.env` → `EXPO_PUBLIC_API_URL`. Cliente en `lib/api.ts`.

| Función | HTTP | Ruta | Devuelve |
|---|---|---|---|
| `getAlertas()` | GET | `/alertas` | Establecimientos en alerta con sus medicamentos anidados |
| `getPeriodos()` | GET | `/periodos` | Lista de periodos disponibles (llena el filtro) |
| `getPredicciones(modelo, region, periodo)` | GET | `/predicciones/{modelo}` | Predicciones filtradas (`anemia`\|`digemid`\|`anomalias`) |
| `simular(...)` | GET | `/simular` | Escenario simulado + recomendación Gemini |
| `simularConAlerta(...)` | POST | `/simular/alerta` | Requiere autorización para enviar por SES |

### Forma de `GET /alertas`

```jsonc
{
  "modo": "riesgo",                    // o "cobertura_actual" si no se dispone del score
  "total_establecimientos": 2695,      // COUNT(*) real, no el tamaño del payload
  "total_alertas": 7011,               // medicamentos en riesgo
  "total_anomalias": 4057,
  "mostrados": 150,                    // establecimientos que viajan en este payload
  "establecimientos": [
    {
      "establecimiento": "C.S. ISIVILLA",
      "departamento": "PUNO",
      "riesgo_max": 0.99,
      "n_medicamentos": 3,
      "medicamentos": [
        { "nombre_med": "HIERRO POLIMALTOSA ...", "riesgo": 0.99, "meses_cobertura_actual": 0.0 },
        { "nombre_med": "ZINC SULFATO ...",       "riesgo": 0.87, "meses_cobertura_actual": 0.25 }
      ]
    }
  ]
}
```

> **`modo`**: la app se adapta al esquema. Si no se cuenta con score predictivo, 
> la API devuelve `cobertura_actual` (ordena por meses); de lo contrario, `riesgo`
> (ordena por probabilidad). La app funciona correctamente en ambos casos.

Contrato completo en [`mobile/lib/types.ts`](../mobile/lib/types.ts). Backend en
[`src/01_bronze/lambdas/mobile_api/handler.py`](../src/01_bronze/lambdas/mobile_api/handler.py).

---

## 5. Notificaciones push locales

`lib/notifications.ts` usa `expo-notifications` **sin servidor de push**: la
notificación se genera en el propio dispositivo tras la respuesta del simulador.

- Requiere **dispositivo físico** (no emulador).
- Canal Android `alertas-minsa` con importancia `HIGH`.
- El permiso se solicita una vez al arrancar (`setupNotifications()` en `App.tsx`).

---

## 6. Decisiones de diseño (por qué está así)

**Alertas agrupadas por establecimiento.** El grano de `pred_cobertura` es
*establecimiento × medicamento*. Una lista plana repetía el mismo EESS y no era
accionable ("¿qué repongo?"). Agrupar convierte cada tarjeta en una orden de compra:
*"C.S. Isivilla — reponer hierro (99%), zinc (87%)"*.

**Riesgo, no meses.** La pestaña de cobertura muestra **probabilidad de
desabastecimiento**, no un número de meses. El pronóstico del número exacto no le
ganaba a "copiar el mes anterior"; el clasificador de riesgo sí aporta (avisa de
quiebres que la persistencia no ve). Ver [`MACHINE_LEARNING.md`](MACHINE_LEARNING.md).

**Conteos reales, no topes.** Los totales son `COUNT(*)` sobre toda la tabla; el
payload viaja recortado (150 EESS). De este modo, la app muestra la magnitud real
en lugar de subreportarla al reflejar solo los elementos paginados.

**Google Maps con degradado.** Sin `GOOGLE_MAPS_API_KEY` el mapa saldría gris en el
APK. La app detecta si la key está configurada (`extra.googleMapsConfigurado`) y, si
falta, muestra un aviso claro en vez de un mapa roto.

---

## 7. Compilar el APK

El proyecto EAS ya está vinculado. Consulta [la guía de compilación](../mobile/README.md)
para elegir el perfil y configurar Maps. El APK de prueba usa el paquete
`pe.gob.minsa.alertas`. Registra la huella SHA-1 del certificado que firmó ese APK.
La firma de un build local puede diferir de la de EAS o de Google Play.

En `mobile/.env` se configuran `EXPO_PUBLIC_API_URL` y `GOOGLE_MAPS_API_KEY`.
Para usar Gemini desde el teléfono configura `GEMINI_API_KEY` en el backend que
atiende esa URL. El archivo de la raíz sirve para el entorno local. No se
incluye la clave de Gemini en la app.

La primera lectura puede tardar mientras Redshift se reactiva. El cliente espera
hasta 35 segundos por intento y admite un reintento ante timeout, 502, 503 o 504.
El POST de correo requiere identidad verificada en API Gateway y no se repite.
Consulta [el procedimiento de autenticación](GITHUB_ACTIONS_CONFIG.md).

## 8. Branding

Iconos y splash se generan con [`mobile/assets/generate_assets.py`](../mobile/assets/generate_assets.py)
(paleta institucional rojo `#D32F2F`, motivo gota + cruz sanitaria). Es una marca
**original**, no el emblema oficial del MINSA.
