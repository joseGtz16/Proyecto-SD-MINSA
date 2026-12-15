/**
 * Cliente axios de la API móvil MINSA (API Gateway HTTP -> Lambda mobile_api).
 * La app NUNCA se conecta directamente a Redshift.
 *
 * API_URL se configura en mobile/.env como EXPO_PUBLIC_API_URL
 * (output de Terraform: api_gateway_url).
 */
import axios from 'axios';
import type { AlertasResponse, PrediccionesResponse, SimulacionResponse } from './types';

const API_URL = process.env.EXPO_PUBLIC_API_URL ?? '';

if (!API_URL) {
  console.warn(
    '[MINSA] EXPO_PUBLIC_API_URL no configurada. Copia mobile/.env.example a ' +
      'mobile/.env y pega el output api_gateway_url de Terraform.'
  );
}

const client = axios.create({
  baseURL: API_URL,
  timeout: 35000, // Margen para recibir la respuesta de API Gateway.
  headers: { 'Content-Type': 'application/json' },
});

// Redshift puede estar reanudándose en la primera lectura de cualquier pantalla.
// Un solo reintento por GET. Repetir el POST podría duplicar el correo.
client.interceptors.response.use(undefined, async (error: unknown) => {
  if (!axios.isAxiosError(error) || error.config?.method !== 'get') throw error;
  const config = error.config as typeof error.config & { reintentado?: boolean };
  const transitorio = ['ECONNABORTED', 'ETIMEDOUT'].includes(error.code ?? '') ||
    [502, 503, 504].includes(error.response?.status ?? 0);
  if (!transitorio || config.reintentado) throw error;
  config.reintentado = true;
  await new Promise(resolve => setTimeout(resolve, 1500));
  return client.request(config);
});

export async function getPeriodos(): Promise<{ periodos: string[] }> {
  const { data } = await client.get<{ periodos: string[] }>('/periodos');
  return data;
}

export async function getAlertas(): Promise<AlertasResponse> {
  const { data } = await client.get<AlertasResponse>('/alertas');
  return data;
}

export async function getPredicciones(
  modelo: 'anemia' | 'digemid' | 'anomalias',
  region?: string,
  periodo?: string
): Promise<PrediccionesResponse> {
  const params: any = {};
  if (region && region !== '(todos)') params.region = region;
  if (periodo && periodo !== '(todos)') params.periodo = periodo;
  
  const { data } = await client.get<PrediccionesResponse>(`/predicciones/${modelo}`, {
    params,
  });
  return data;
}

export async function simular(
  departamento: string,
  reduccionStock: number,
  incrementoAnemia: number
): Promise<SimulacionResponse> {
  const { data } = await client.get<SimulacionResponse>('/simular', {
    params: {
      departamento,
      reduccion_stock: reduccionStock,
      incremento_anemia: incrementoAnemia,
    },
  });
  return data;
}

export async function simularConAlerta(
  departamento: string,
  reduccionStock: number,
  incrementoAnemia: number,
  accessToken?: string
): Promise<SimulacionResponse> {
  if (accessToken && !API_URL.startsWith('https://')) {
    throw new Error('Para enviar un token se requiere una API HTTPS.');
  }
  const { data } = await client.post<SimulacionResponse>('/simular/alerta', {
    departamento,
    reduccion_stock: reduccionStock,
    incremento_anemia: incrementoAnemia,
  }, accessToken ? { headers: { Authorization: 'Bearer ' + accessToken } } : undefined);
  return data;
}
