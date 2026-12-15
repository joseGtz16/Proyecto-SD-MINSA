/**
 * Pantalla 1 — Alertas de desabastecimiento.
 *
 * UNA TARJETA = UN ESTABLECIMIENTO. Al tocarla se despliegan los medicamentos
 * que se le están agotando.
 *
 * Antes era una lista plana de miles de filas donde el mismo EESS aparecía ~8
 * veces seguidas con cifras distintas y sin decir de qué medicamento hablaba
 * ninguna: para un ejecutivo, ruido sobre el que no se puede actuar.
 */
import { Picker } from '@react-native-picker/picker';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { FlatList, Pressable, RefreshControl, StyleSheet, View } from 'react-native';
import { ActivityIndicator, Button, Card, Text } from 'react-native-paper';
import { getAlertas } from '../lib/api';
import type { AlertasResponse, EessAlerta, Nivel } from '../lib/types';

const COLORES: Record<Nivel, string> = {
  rojo: '#D32F2F',
  amarillo: '#F59E0B',
  verde: '#16A34A',
};

function Fila({ etiqueta, valor }: { etiqueta: string; valor: string }) {
  return (
    <View style={styles.kpi}>
      <Text style={styles.kpiValor}>{valor}</Text>
      <Text style={styles.kpiEtiqueta}>{etiqueta}</Text>
    </View>
  );
}

function TarjetaEess({ item }: { item: EessAlerta }) {
  const [abierta, setAbierta] = useState(false);
  const color = COLORES[item.nivel] ?? COLORES.amarillo;

  return (
    <Card style={[styles.card, { borderLeftColor: color }]} mode="elevated">
      <Pressable onPress={() => setAbierta((v) => !v)} android_ripple={{ color: '#EEE' }}>
        <Card.Content style={styles.cabecera}>
          <View style={{ flex: 1, paddingRight: 8 }}>
            <Text style={styles.nombre} numberOfLines={2}>
              {item.establecimiento ?? `EESS ${item.codigo_renipress}`}
            </Text>
            <Text style={styles.depto}>{item.departamento}</Text>
            <Text style={styles.resumen}>
              {item.n_medicamentos} medicamento{item.n_medicamentos === 1 ? '' : 's'} en riesgo
              {item.n_anomalias > 0 ? ` · ${item.n_anomalias} anomalía${item.n_anomalias === 1 ? '' : 's'}` : ''}
            </Text>
          </View>
          <View style={{ alignItems: 'flex-end' }}>
            <View style={[styles.badge, { backgroundColor: color }]}>
              <Text style={styles.badgeTexto}>
                {item.riesgo_max != null
                  ? `${Math.round(item.riesgo_max * 100)}% riesgo`
                  : item.meses_cobertura_min != null
                    ? `${item.meses_cobertura_min.toFixed(1)} meses`
                    : 'Sin cobertura informada'}
              </Text>
            </View>
            <Text style={styles.chevron}>{abierta ? '▲' : '▼'}</Text>
          </View>
        </Card.Content>
      </Pressable>

      {abierta && (
        <Card.Content style={styles.detalle}>
          {item.medicamentos.map((m, i) => (
            <View key={`${m.codigo_med}-${i}`} style={styles.medFila}>
              <View style={[styles.punto, { backgroundColor: COLORES[m.nivel] ?? color }]} />
              <View style={{ flex: 1 }}>
                <Text style={styles.medNombre} numberOfLines={2}>
                  {/* Hasta que corra la inferencia nueva, pred_cobertura no trae el
                      medicamento. Se dice explicitamente en vez de dejar el hueco. */}
                  {m.nombre_med ?? m.codigo_med ?? 'Medicamento sin identificar'}
                </Text>
                {m.categoria_med ? (
                  <Text style={styles.medCategoria}>{m.categoria_med}</Text>
                ) : null}
              </View>
              <View style={{ alignItems: 'flex-end' }}>
                <Text style={[styles.medMeses, { color: COLORES[m.nivel] ?? color }]}>
                  {m.riesgo != null
                    ? `${Math.round(m.riesgo * 100)}%`
                    : m.meses_cobertura_actual != null
                      ? `${Number(m.meses_cobertura_actual).toFixed(1)} m`
                      : '—'}
                </Text>
                {m.riesgo != null && m.meses_cobertura_actual != null ? (
                  <Text style={styles.medContexto}>
                    hoy {Number(m.meses_cobertura_actual).toFixed(1)} m
                  </Text>
                ) : null}
              </View>
            </View>
          ))}
          {item.periodo ? (
            <Text style={styles.pie}>Proyección para el periodo {item.periodo}</Text>
          ) : null}
        </Card.Content>
      )}
    </Card>
  );
}

export default function AlertasScreen() {
  const [data, setData] = useState<AlertasResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [departamento, setDepartamento] = useState<string>('(todos)');

  const cargar = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await getAlertas());
    } catch (e: any) {
      setError(e?.message ?? 'Error consultando /alertas');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    cargar();
  }, [cargar]);

  const todos = data?.establecimientos ?? [];

  // El filtro se arma con los departamentos que REALMENTE tienen alertas, no con
  // una lista fija: así no se ofrecen filtros que devuelven cero resultados.
  const departamentos = useMemo(
    () => ['(todos)', ...Array.from(new Set(todos.map((e) => e.departamento))).sort()],
    [todos]
  );
  const visibles = useMemo(
    () => (departamento === '(todos)' ? todos : todos.filter((e) => e.departamento === departamento)),
    [todos, departamento]
  );

  return (
    <View style={styles.container}>
      <View style={styles.header}>
        <Text variant="titleLarge" style={styles.titulo}>
          Alertas de desabastecimiento
        </Text>
        <Button mode="contained" onPress={cargar} loading={loading} buttonColor="#D32F2F" compact>
          Actualizar
        </Button>
      </View>

      {data && (
        <View style={styles.kpis}>
          <Fila
            etiqueta="establecimientos"
            valor={(data.total_establecimientos ?? 0).toLocaleString('es-PE')}
          />
          <Fila
            etiqueta="medicamentos en riesgo"
            valor={(data.total_alertas ?? 0).toLocaleString('es-PE')}
          />
          <Fila
            etiqueta="anomalías de stock"
            valor={(data.total_anomalias ?? 0).toLocaleString('es-PE')}
          />
        </View>
      )}

      {data && (
        <Text style={styles.leyenda}>
          Toca un establecimiento para ver sus medicamentos. El <Text style={{ fontWeight: '700' }}>%</Text> es
          el riesgo de que se agote el próximo mes; "hoy Xm" son los meses de stock actuales.
        </Text>
      )}

      {data && data.total_establecimientos > data.mostrados && (
        <Text style={styles.aviso}>
          Se muestran los {data.mostrados} establecimientos más críticos de{' '}
          {data.total_establecimientos.toLocaleString('es-PE')}.
        </Text>
      )}

      {departamentos.length > 1 && (
        <View style={styles.pickerBox}>
          <Picker selectedValue={departamento} onValueChange={setDepartamento} style={styles.picker}>
            {departamentos.map((d) => (
              <Picker.Item key={d} label={d === '(todos)' ? 'Todos los departamentos' : d} value={d} />
            ))}
          </Picker>
        </View>
      )}

      {error && (
        <Text style={styles.error}>{error}. Verifica EXPO_PUBLIC_API_URL.</Text>
      )}

      {loading && !data ? (
        <ActivityIndicator size="large" style={{ marginTop: 40 }} color="#D32F2F" />
      ) : (
        <FlatList
          data={visibles}
          keyExtractor={(it) => it.codigo_renipress}
          renderItem={({ item }) => <TarjetaEess item={item} />}
          refreshControl={<RefreshControl refreshing={loading} onRefresh={cargar} colors={['#D32F2F']} />}
          ListEmptyComponent={
            !loading ? (
              <Text style={styles.vacio}>
                {departamento === '(todos)'
                  ? `Sin alertas: todos los establecimientos superan el umbral de ${data?.umbral_meses ?? 2} meses.`
                  : `Sin alertas en ${departamento}.`}
              </Text>
            ) : undefined
          }
          contentContainerStyle={{ paddingBottom: 24 }}
        />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, padding: 12, backgroundColor: '#F7F8FA' },
  header: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 10,
  },
  titulo: { color: '#0F1419', fontWeight: 'bold', flex: 1, fontSize: 18 },

  kpis: {
    flexDirection: 'row',
    backgroundColor: '#FFF',
    borderRadius: 12,
    paddingVertical: 12,
    marginBottom: 10,
    elevation: 1,
  },
  kpi: { flex: 1, alignItems: 'center' },
  kpiValor: { fontSize: 18, fontWeight: '700', color: '#D32F2F' },
  kpiEtiqueta: { fontSize: 10, color: '#6B7280', textAlign: 'center', marginTop: 2 },

  aviso: { fontSize: 11, color: '#6B7280', marginBottom: 8, fontStyle: 'italic' },
  leyenda: {
    fontSize: 11,
    color: '#4B5563',
    backgroundColor: '#F0F4F8',
    borderRadius: 8,
    paddingHorizontal: 12,
    paddingVertical: 8,
    marginBottom: 10,
    lineHeight: 16,
  },

  pickerBox: {
    borderWidth: 1,
    borderColor: '#EEF0F3',
    borderRadius: 8,
    backgroundColor: '#FFF',
    overflow: 'hidden',
    height: 48,
    justifyContent: 'center',
    marginBottom: 10,
  },
  picker: { height: 48, color: '#0F1419' },

  card: {
    marginBottom: 10,
    borderLeftWidth: 5,
    backgroundColor: '#FFF',
    borderRadius: 12,
  },
  cabecera: { flexDirection: 'row', alignItems: 'center', paddingVertical: 14 },
  nombre: { fontSize: 14, fontWeight: '600', color: '#0F1419' },
  depto: { fontSize: 12, color: '#9CA3AF', marginTop: 2 },
  resumen: { fontSize: 12, color: '#4B5563', marginTop: 4 },

  badge: { paddingHorizontal: 10, paddingVertical: 4, borderRadius: 999 },
  badgeTexto: { color: '#FFF', fontSize: 12, fontWeight: '700' },
  chevron: { color: '#9CA3AF', fontSize: 10, marginTop: 6 },

  detalle: { borderTopWidth: 1, borderTopColor: '#EEF0F3', paddingTop: 10 },
  medFila: { flexDirection: 'row', alignItems: 'center', paddingVertical: 7 },
  punto: { width: 8, height: 8, borderRadius: 4, marginRight: 10 },
  medNombre: { fontSize: 13, color: '#0F1419' },
  medCategoria: { fontSize: 11, color: '#9CA3AF', marginTop: 1 },
  medMeses: { fontSize: 14, fontWeight: '700', marginLeft: 8 },
  medContexto: { fontSize: 10, color: '#9CA3AF', marginLeft: 8 },
  pie: { fontSize: 11, color: '#9CA3AF', marginTop: 8, fontStyle: 'italic' },

  error: { color: '#D32F2F', marginBottom: 8 },
  vacio: { textAlign: 'center', marginTop: 40, color: '#6B7280' },
});
