// Tipos compartidos de la API móvil MINSA

export type Nivel = 'rojo' | 'amarillo' | 'verde';

/** Un medicamento en riesgo de desabastecimiento dentro de un establecimiento. */
export interface MedicamentoEnRiesgo {
  codigo_med: string | null;
  nombre_med: string | null;
  categoria_med: string | null;
  /** Cobertura ACTUAL en meses (contexto). */
  meses_cobertura_actual: number | null;
  /** Probabilidad (0-1) de caer en desabastecimiento el mes que viene. El modelo. */
  riesgo: number | null;
  nivel: Nivel;
}

/** Una tarjeta = UN establecimiento, con los medicamentos en riesgo.
 *  Antes la API devolvia una lista plana donde el mismo EESS salia ~8 veces
 *  seguidas sin decir de que medicamento hablaba cada fila. */
export interface EessAlerta {
  codigo_renipress: string;
  establecimiento: string | null;
  departamento: string;
  periodo: string | null;
  nivel: Nivel;
  /** Riesgo del peor medicamento (0-1): define la urgencia del establecimiento. */
  riesgo_max: number | null;
  meses_cobertura_min: number | null;
  n_medicamentos: number;
  n_anomalias: number;
  medicamentos: MedicamentoEnRiesgo[];
}

export interface AlertasResponse {
  umbral_meses: number;
  anomaly_threshold: number;
  /** 'riesgo' cuando el modelo nuevo ya cargó; 'cobertura_actual' en la ventana previa. */
  modo?: 'riesgo' | 'cobertura_actual';
  establecimientos: EessAlerta[];
  /** Conteos REALES en Redshift (COUNT(*)), no el tamaño del payload. */
  total_establecimientos: number;
  total_alertas: number;
  total_stock: number;
  total_anomalias: number;
  /** Cuantos establecimientos viajan en este payload. */
  mostrados: number;
}

export interface Prediccion {
  codigo_renipress: string;
  establecimiento: string;
  departamento: string;
  periodo: string;
  prediccion?: string; // Anemia o Anomalia ('anomalia' | 'normal')
  score?: number | string; // probabilidad o anomaly_score
  meses_cobertura_pred?: number | string;
  codigo_med?: string;
  latitud?: number | string;
  longitud?: number | string;
  version: string;
}

export interface PrediccionesResponse {
  modelo: string;
  /** Tabla de origen en Redshift. La Lambda la devuelve como `tabla` (no `modelo_db`). */
  tabla: string;
  total: number;
  predicciones: Prediccion[];
}

export interface EessCritico {
  codigo_renipress: string;
  establecimiento: string;
  departamento: string;
  meses_cobertura_actual: number;
  meses_cobertura_sim: number;
  nivel: Nivel;
}

export interface SimulacionResponse {
  escenario: {
    departamento: string;
    reduccion_stock: number;
    incremento_anemia: number;
  };
  umbral_meses: number;
  eess_evaluados: number;
  eess_criticos: number;
  criticos: EessCritico[];
  recomendacion_gemini: string;
  alerta?: {
    email_enviado: boolean;
    message_id?: string;
    destinatario?: string;
    motivo?: string;
  };
}
