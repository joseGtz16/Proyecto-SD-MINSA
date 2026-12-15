import { Picker } from '@react-native-picker/picker';
import Constants from 'expo-constants';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { FlatList, RefreshControl, StyleSheet, View } from 'react-native';
import MapView, { Marker } from 'react-native-maps';
import { ActivityIndicator, Card, SegmentedButtons, Switch, Text } from 'react-native-paper';
import { getPeriodos, getPredicciones } from '../lib/api';
import { DEPARTAMENTOS } from '../lib/departamentos';
import type { Prediccion } from '../lib/types';

type Tab = 'anemia' | 'digemid' | 'anomalias';

// app.config.js lo pone en true solo si GOOGLE_MAPS_API_KEY está definida. Sin
// key, un <MapView> en el APK se pinta GRIS y sin explicación; mejor decirlo.
const MAPA_DISPONIBLE: boolean =
  Constants.executionEnvironment === 'storeClient' ||
  Boolean(Constants.expoConfig?.extra?.googleMapsConfigurado);

export default function PrediccionesScreen() {
  const [tab, setTab] = useState<Tab>('anemia');
  const [items, setItems] = useState<Prediccion[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [showMap, setShowMap] = useState(false);
  // Se siembra con '(todos)' para que el Picker NUNCA quede sin items: si arranca
  // en [] renderiza cero opciones y se ve como un selector muerto que no abre,
  // que es exactamente lo que pasaba cuando GET /periodos devolvía 404.
  const [periodos, setPeriodos] = useState<string[]>(['(todos)']);
  const [periodo, setPeriodo] = useState<string>('(todos)');
  const [departamento, setDepartamento] = useState<string>('(todos)');
  // Error propio: `cargar()` hace setError(null) en cada fetch y borraría este aviso.
  const [periodosError, setPeriodosError] = useState<string | null>(null);

  const cargarPeriodos = async () => {
    try {
      const res = await getPeriodos();
      if (res.periodos?.length) {
        setPeriodos(['(todos)', ...res.periodos]);
        setPeriodosError(null);
      }
    } catch (e: any) {
      // Antes esto era un console.error mudo: el filtro quedaba vacío y no había
      // ninguna señal de por qué. Ahora se degrada a '(todos)' y se avisa.
      setPeriodosError('No se pudo cargar la lista de periodos — se muestran todos.');
    }
  };

  const solicitud = useRef(0);
  const cargar = useCallback(async (t: Tab, reg: string, per: string) => {
    const id = ++solicitud.current;
    setItems([]);
    setLoading(true);
    setError(null);
    try {
      const res = await getPredicciones(t, reg, per);
      if (id === solicitud.current) setItems(res.predicciones);
    } catch (e: any) {
      if (id !== solicitud.current) return;
      setError(e?.message ?? 'Error consultando predicciones');
      setItems([]);
    } finally {
      if (id === solicitud.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    cargarPeriodos();
  }, []);

  useEffect(() => {
    cargar(tab, departamento, periodo);
  }, [tab, departamento, periodo, cargar]);

  const renderContextCard = () => {
    let title = '';
    let body = '';
    if (tab === 'anemia') {
      title = 'Objetivo: Estimar riesgo de anemia antes de la prueba de hemoglobina.';
      body = 'Recomendación: Tamizar primero a los pacientes en Alto riesgo.';
    } else if (tab === 'digemid') {
      title = 'Objetivo: Anticipar el riesgo de desabastecimiento del próximo mes.';
      body = 'Recomendación: Reponer antes en los establecimientos con mayor % de riesgo.';
    } else {
      title = 'Objetivo: Detectar mermas inusuales de stock.';
      body = 'Recomendación: Iniciar revisión o auditoría técnica en los EESS marcados.';
    }
    return (
      <View style={styles.contextCard}>
        <Text style={styles.contextTitle}>{title}</Text>
        <Text style={styles.contextBody}>{body}</Text>
      </View>
    );
  };

  const renderItem = ({ item }: { item: Prediccion }) => {
    let detalle = '';
    let color = '#4B5563';
    let labelColor = '#FFFFFF';
    let labelBg = '#16A34A';
    let label = 'Ok';

    if (tab === 'anemia') {
      // El modelo devuelve niveles de RIESGO ("Alto riesgo" / "Riesgo medio" /
      // "Bajo riesgo"), no severidad clínica: predice la probabilidad de anemia
      // ANTES de la prueba de hemoglobina, para priorizar el tamizaje.
      detalle = item.score != null ? `${(Number(item.score) * 100).toFixed(0)}% riesgo` : '';
      if (/alto/i.test(item.prediccion ?? '')) {
        labelBg = '#FDECEA';
        labelColor = '#DC2626';
        label = 'Alto';
      } else if (/medio/i.test(item.prediccion ?? '')) {
        labelBg = '#FEF3C7';
        labelColor = '#F59E0B';
        label = 'Medio';
      } else {
        labelBg = '#D1FAE5';
        labelColor = '#16A34A';
        label = 'Bajo';
      }
    } else if (tab === 'digemid') {
      // score = riesgo_pred (probabilidad de desabastecimiento el mes que viene).
      // meses_cobertura_pred = cobertura actual (contexto). El estado lo decide
      // el modelo via prediccion ('critico'/'ok'), no un umbral de meses local.
      const riesgo = item.score != null ? Number(item.score) : null;
      const m = item.meses_cobertura_pred;
      detalle =
        riesgo != null
          ? `${Math.round(riesgo * 100)}% riesgo${m != null ? ` · hoy ${Number(m).toFixed(1)}m` : ''}`
          : m != null
            ? `${Number(m).toFixed(1)} meses stock`
            : '—';
      if (/critico/i.test(item.prediccion ?? '')) {
        labelBg = '#DC2626';
        label = 'En riesgo';
      } else {
        labelBg = '#16A34A';
        label = 'Ok';
      }
    } else {
      detalle = `Score: ${item.score != null ? Number(item.score).toFixed(2) : '—'}`;
      labelBg = item.prediccion === 'anomalia' ? '#DC2626' : '#16A34A';
      label = item.prediccion === 'anomalia' ? 'Crítico' : 'Ok';
      if (item.codigo_med) {
        detalle += ` · Med: ${item.codigo_med}`;
      }
    }

    return (
      <Card style={styles.itemCard} mode="elevated">
        <Card.Content style={styles.itemContent}>
          <View style={{ flex: 1 }}>
            <Text style={styles.itemTitle} numberOfLines={1}>
              {item.establecimiento ?? `EESS ${item.codigo_renipress}`}
            </Text>
            <Text style={styles.itemSubtitle}>
              {item.departamento}
            </Text>
          </View>
          <View style={{ alignItems: 'flex-end', justifyContent: 'center' }}>
            <View style={[styles.badge, { backgroundColor: labelBg }]}>
              <Text style={{ color: labelColor, fontSize: 11, fontWeight: 'bold' }}>{label}</Text>
            </View>
            <Text style={styles.itemValue}>{detalle}</Text>
          </View>
        </Card.Content>
      </Card>
    );
  };

  // La API entrega primero el mayor riesgo. Mostrar un marcador por EESS.
  const vistos = new Set<string>();
  const mapMarkers = items.filter(it => {
    const lat = Number(it.latitud), lon = Number(it.longitud);
    if (!Number.isFinite(lat) || !Number.isFinite(lon) ||
        lat < -19 || lat > 1 || lon < -82 || lon > -68) return false;
    const id = it.codigo_renipress || [lat, lon].join(',');
    if (vistos.has(id)) return false;
    vistos.add(id);
    return true;
  });

  // Estado vacío CON contexto: si no hay datos de anemia para el departamento
  // elegido, se explica por qué (el modelo de anemia solo cubre 4 regiones) en
  // vez de dejar al usuario con un "sin resultados" que parece un error.
  const renderVacio = () => {
    const dep = departamento.toUpperCase();
    if (tab === 'anemia' && dep !== '(TODOS)' && !REGIONES_ANEMIA.includes(dep)) {
      return (
        <View style={styles.vacioBox}>
          <Text style={styles.vacioTitulo}>Sin datos de anemia para {departamento}</Text>
          <Text style={styles.vacioTexto}>
            El modelo de riesgo de anemia cubre solo las 4 regiones priorizadas:
            Puno, Loreto, Apurímac y Moquegua. Para {departamento} sí hay datos de
            Cobertura y Anomalías.
          </Text>
        </View>
      );
    }
    return <Text style={styles.vacio}>No hay resultados para este filtro.</Text>;
  };

  return (
    <View style={styles.container}>
      {/* Filtros. mode="dropdown" + altura fija evita que el texto se corte. */}
      <View style={styles.filtersRow}>
        <View style={styles.pickerBox}>
          <Text style={styles.pickerLabel}>Periodo</Text>
          <Picker
            selectedValue={periodo}
            onValueChange={setPeriodo}
            style={styles.picker}
            mode="dropdown"
          >
            {periodos.map((p) => (
              <Picker.Item key={p} label={p === '(todos)' ? 'Todos' : p} value={p}
                style={styles.pickerItem} />
            ))}
          </Picker>
        </View>
        <View style={{ width: 8 }} />
        <View style={styles.pickerBox}>
          <Text style={styles.pickerLabel}>Departamento</Text>
          <Picker
            selectedValue={departamento}
            onValueChange={setDepartamento}
            style={styles.picker}
            mode="dropdown"
          >
            {['(todos)', ...DEPARTAMENTOS].map((d) => (
              <Picker.Item key={d} label={d === '(todos)' ? 'Todos' : d} value={d}
                style={styles.pickerItem} />
            ))}
          </Picker>
        </View>
      </View>

      {/* Context Card */}
      {renderContextCard()}

      {/* Segmented Control */}
      <SegmentedButtons
        value={tab}
        onValueChange={(v) => setTab(v as Tab)}
        buttons={[
          { value: 'anemia', label: 'Anemia' },
          { value: 'digemid', label: 'Cobertura' },
          { value: 'anomalias', label: 'Anomalías' },
        ]}
        style={styles.segmented}
        theme={{ colors: { secondaryContainer: '#FDECEA', onSecondaryContainer: '#D32F2F' } }}
      />

      <View style={styles.mapToggle}>
        <Text style={{ color: '#4B5563', fontWeight: '500' }}>Vista de Mapa</Text>
        <Switch value={showMap} onValueChange={setShowMap} color="#D32F2F" />
      </View>

      {/* Leyenda: qué significan los números de esta pestaña (para no técnicos). */}
      <View style={styles.leyenda}>
        <Text style={styles.leyendaTexto}>{LEYENDAS[tab]}</Text>
      </View>

      {periodosError && <Text style={styles.aviso}>{periodosError}</Text>}
      {error && <Text style={styles.error}>{error}</Text>}

      {loading && items.length === 0 ? (
        <ActivityIndicator size="large" style={{ marginTop: 40 }} color="#D32F2F" />
      ) : showMap && !MAPA_DISPONIBLE ? (
        <View style={styles.mapFallback}>
          <Text style={styles.mapFallbackTitulo}>Mapa no disponible</Text>
          <Text style={styles.mapFallbackTexto}>
            Falta configurar GOOGLE_MAPS_API_KEY. Desactiva "Vista de Mapa" para ver
            los {items.length} establecimientos como lista.
          </Text>
        </View>
      ) : showMap && !mapMarkers.length ? (
        <View style={styles.mapFallback}>
          <Text style={styles.mapFallbackTitulo}>Sin ubicaciones disponibles</Text>
          <Text style={styles.mapFallbackTexto}>
            Ningún registro de esta consulta tiene coordenadas válidas. Cambia los filtros o vuelve a la lista.
          </Text>
        </View>
      ) : showMap ? (
        <View style={styles.mapContainer}>
          <Text style={styles.aviso}>{mapMarkers.length} establecimientos ubicados · {items.length} registros consultados</Text>
          <MapView
            style={styles.map}
            initialRegion={{
              latitude: -9.19,
              longitude: -75.0152,
              latitudeDelta: 15,
              longitudeDelta: 15,
            }}
          >
            {mapMarkers.map((it, idx) => {
              let pinColor = '#16A34A'; // green
              if (tab === 'anemia' && /alto/i.test(it.prediccion ?? '')) pinColor = '#DC2626';
              if (tab === 'digemid' && /critico/i.test(it.prediccion ?? '')) pinColor = '#DC2626';
              if (tab === 'anomalias' && it.prediccion === 'anomalia') pinColor = '#DC2626';

              return (
                <Marker
                  key={`${it.codigo_renipress}-${idx}`}
                  coordinate={{
                    latitude: Number(it.latitud),
                    longitude: Number(it.longitud),
                  }}
                  title={it.establecimiento}
                  description={`${it.prediccion} ${it.score != null ? `(${it.score})` : ''}`}
                  pinColor={pinColor}
                />
              );
            })}
          </MapView>
        </View>
      ) : (
        <FlatList
          data={items}
          keyExtractor={(it, i) => `${it.codigo_renipress}-${it.periodo}-${i}`}
          renderItem={renderItem}
          contentContainerStyle={{ paddingBottom: 20 }}
          refreshControl={
            <RefreshControl refreshing={loading} onRefresh={() => cargar(tab, departamento, periodo)} colors={['#D32F2F']} />
          }
          ListEmptyComponent={!loading ? renderVacio() : undefined}
        />
      )}
    </View>
  );
}

// Regiones que SÍ tienen datos de anemia (silver_his se enfoca en las 4 criticas).
const REGIONES_ANEMIA = ['PUNO', 'LORETO', 'APURIMAC', 'MOQUEGUA'];

// Explicación de qué significan los números de cada pestaña, en lenguaje llano.
const LEYENDAS: Record<Tab, string> = {
  anemia:
    '🔴 Alto · 🟠 Medio · 🟢 Bajo riesgo. El % es la probabilidad de anemia estimada ANTES de la prueba de sangre, para priorizar a quién tamizar.',
  digemid:
    'El % es el riesgo de que el medicamento se agote el PRÓXIMO mes. "hoy Xm" = meses de stock que le quedan ahora. 🔴 = en riesgo.',
  anomalias:
    'El score mide qué tan inusual es el registro de inventario (mayor = más raro). Sirve para priorizar auditorías, no es una acusación.',
};

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: '#F7F8FA',
    padding: 16,
  },
  filtersRow: {
    flexDirection: 'row',
    marginBottom: 12,
  },
  pickerBox: {
    flex: 1,
    borderWidth: 1,
    borderColor: '#EEF0F3',
    borderRadius: 8,
    backgroundColor: '#FFF',
    overflow: 'hidden',
    height: 62,
    paddingTop: 4,
  },
  pickerLabel: {
    fontSize: 10,
    color: '#9CA3AF',
    marginLeft: 12,
    marginTop: 2,
  },
  picker: {
    height: 44,
    color: '#0F1419',
    marginTop: -6,
  },
  pickerItem: {
    fontSize: 15,
  },
  leyenda: {
    backgroundColor: '#F0F4F8',
    borderRadius: 8,
    paddingHorizontal: 12,
    paddingVertical: 8,
    marginBottom: 10,
  },
  leyendaTexto: {
    fontSize: 11,
    color: '#4B5563',
    lineHeight: 16,
  },
  vacioBox: {
    marginTop: 30,
    marginHorizontal: 20,
    padding: 16,
    backgroundColor: '#FFF',
    borderRadius: 12,
    borderWidth: 1,
    borderColor: '#EEF0F3',
  },
  vacioTitulo: {
    fontSize: 15,
    fontWeight: '700',
    color: '#0F1419',
    marginBottom: 6,
    textAlign: 'center',
  },
  vacioTexto: {
    fontSize: 13,
    color: '#4B5563',
    textAlign: 'center',
    lineHeight: 19,
  },
  contextCard: {
    backgroundColor: '#FDECEA',
    borderLeftWidth: 4,
    borderLeftColor: '#D32F2F',
    padding: 12,
    borderRadius: 8,
    marginBottom: 16,
  },
  contextTitle: {
    color: '#B71C1C',
    fontWeight: '600',
    fontSize: 14,
    marginBottom: 4,
  },
  contextBody: {
    color: '#B71C1C',
    fontSize: 13,
  },
  segmented: {
    marginBottom: 12,
  },
  mapToggle: {
    flexDirection: 'row',
    justifyContent: 'flex-end',
    alignItems: 'center',
    marginBottom: 8,
  },
  mapContainer: {
    flex: 1,
    borderRadius: 12,
    overflow: 'hidden',
  },
  mapFallback: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    padding: 24,
    backgroundColor: '#FFF',
    borderRadius: 12,
  },
  mapFallbackTitulo: {
    fontSize: 16,
    fontWeight: '700',
    color: '#0F1419',
    marginBottom: 8,
  },
  mapFallbackTexto: {
    fontSize: 13,
    color: '#4B5563',
    textAlign: 'center',
    lineHeight: 19,
  },
  map: {
    width: '100%',
    height: '100%',
  },
  itemCard: {
    marginBottom: 12,
    backgroundColor: '#FFF',
    borderRadius: 12,
    shadowColor: '#0F1419',
    shadowOffset: { width: 0, height: 1 },
    shadowOpacity: 0.04,
    shadowRadius: 2,
    elevation: 2,
  },
  itemContent: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    padding: 16,
  },
  itemTitle: {
    fontSize: 14,
    fontWeight: '600',
    color: '#0F1419',
    marginBottom: 4,
  },
  itemSubtitle: {
    fontSize: 12,
    color: '#9CA3AF',
  },
  itemValue: {
    fontSize: 14,
    fontWeight: '700',
    color: '#0F1419',
    marginTop: 4,
    textAlign: 'right',
  },
  badge: {
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 999,
    alignSelf: 'flex-end',
  },
  error: {
    color: '#DC2626',
    textAlign: 'center',
    marginBottom: 10,
  },
  aviso: {
    color: '#B45309',
    textAlign: 'center',
    fontSize: 12,
    marginBottom: 6,
  },
  vacio: {
    textAlign: 'center',
    marginTop: 30,
    color: '#9CA3AF',
    fontStyle: 'italic',
  },
});
