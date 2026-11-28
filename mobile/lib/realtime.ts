/**
 * Alertas en TIEMPO REAL vía WebSocket (realtime-gateway de la nube privada).
 *
 * Antes la app solo se enteraba de una alerta si el usuario abría la pantalla o
 * corría una simulación (pull). Con el gateway WebSocket el servidor empuja (push)
 * los eventos alert.* en cuanto el gold-loader confirma la carga (2PC + outbox).
 *
 * EXPO_PUBLIC_WS_URL=ws://<ip-de-la-pc>/ws        (nube privada, vía gateway nginx)
 * Sin la variable, el módulo no hace nada (modo nube pública: API Gateway + Lambda).
 *
 * Con AUTH_ENABLED=true el gateway exige un JWT OIDC (?token=); se pasa `obtenerToken`,
 * que se consulta en CADA reconexión para no reutilizar un token vencido (cierre 4401).
 */
import { notificarSimulacionCritica } from './notifications';

const WS_URL = process.env.EXPO_PUBLIC_WS_URL ?? '';

type AlertEvent = {
  type: string;
  payload: { departamento?: string; eess_criticos?: number; periodo?: string };
};

/** Abre la conexión con reconexión exponencial. Devuelve una función para cerrarla. */
export function conectarAlertasEnVivo(
  onAlerta?: (e: AlertEvent) => void,
  obtenerToken?: () => Promise<string | null>,
): () => void {
  if (!WS_URL) return () => undefined;
  let ws: WebSocket | null = null;
  let cerrado = false;
  let espera = 1000;

  const abrir = async () => {
    const token = obtenerToken ? await obtenerToken().catch(() => null) : null;
    if (cerrado) return;
    const auth = token ? `&token=${encodeURIComponent(token)}` : '';
    ws = new WebSocket(`${WS_URL}?types=alert.${auth}`);
    ws.onopen = () => {
      espera = 1000;
    };
    ws.onmessage = (msg) => {
      try {
        const data = JSON.parse(String(msg.data));
        if (data.kind !== 'alert') return;
        const e = data.event as AlertEvent;
        onAlerta?.(e);
        notificarSimulacionCritica(e.payload.eess_criticos ?? 0, e.payload.departamento ?? '');
      } catch {
        // mensaje no JSON: se ignora
      }
    };
    ws.onclose = () => {
      if (cerrado) return;
      setTimeout(abrir, espera);
      espera = Math.min(espera * 2, 30000);
    };
  };

  void abrir();
  return () => {
    cerrado = true;
    ws?.close();
  };
}
