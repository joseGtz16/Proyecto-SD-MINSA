/**
 * Pantalla 2 — Simulador de escenarios.
 * Selector de departamento (25 del Perú) + sliders de reducción de stock
 * (0-100%) y aumento de anemia (0-200%). Llama a GET /simular; si hay EESSs
 * críticos dispara una notificación push LOCAL. Botón adicional para
 * POST /simular/alerta (email SES).
 */
import Slider from '@react-native-community/slider';
import { Picker } from '@react-native-picker/picker';
import React, { useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import { ActivityIndicator, Button, Card, Divider, Snackbar, Text, TextInput } from 'react-native-paper';
import Markdown from '../components/Markdown';
import { simular, simularConAlerta } from '../lib/api';
import { DEPARTAMENTOS } from '../lib/departamentos';
import { notificarSimulacionCritica } from '../lib/notifications';
import type { SimulacionResponse } from '../lib/types';

const requiereToken = process.env.EXPO_PUBLIC_API_URL?.startsWith('https://') ?? false;

export default function SimuladorScreen() {
  const [token, setToken] = useState('');
  const [departamento, setDepartamento] = useState<string>('PUNO');
  const [reduccion, setReduccion] = useState<number>(30);
  const [incremento, setIncremento] = useState<number>(0);
  const [resultado, setResultado] = useState<SimulacionResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [enviando, setEnviando] = useState(false);
  const [snack, setSnack] = useState<string | null>(null);

  const ocupado = loading || enviando;

  const ejecutar = async () => {
    setLoading(true);
    setResultado(null);
    try {
      const res = await simular(departamento, reduccion, incremento);
      setResultado(res);
      // Notificación push local si el escenario produce EESSs críticos
      if (res.eess_criticos > 0) {
        await notificarSimulacionCritica(res.eess_criticos, res.escenario.departamento)
          .catch(() => setSnack('Simulación lista. No se pudo mostrar la notificación local.'));
      }
    } catch (e: any) {
      setSnack(`Error simulando: ${e?.message ?? e}`);
    } finally {
      setLoading(false);
    }
  };

  const enviarAlerta = async () => {
    setEnviando(true);
    try {
      const res = await simularConAlerta(departamento, reduccion, incremento, token.trim());
      setResultado(res);
      if (res.alerta?.email_enviado) {
        setSnack(`✓ Alerta enviada por email a ${res.alerta.destinatario}`);
      } else {
        setSnack(res.alerta?.motivo ?? 'No se envió email');
      }
    } catch (e: any) {
      if ([401, 403].includes(e?.response?.status)) {
        setSnack('Acceso denegado. Verifica tu token y el permiso para enviar alertas.');
      } else {
        setSnack('No se pudo confirmar el envío. Verifica el correo antes de reintentar.');
      }
    } finally {
      setToken('');
      setEnviando(false);
    }
  };

  return (
    <ScrollView style={styles.container} contentContainerStyle={{ paddingBottom: 32 }}>
      <Card style={styles.card} mode="outlined">
        <Card.Content>
          <Text variant="titleMedium" style={styles.label}>
            Departamento
          </Text>
          <View style={styles.pickerBox}>
            <Picker
              selectedValue={departamento}
              enabled={!ocupado}
              onValueChange={value => { setDepartamento(value); setResultado(null); }}
              style={styles.picker}
              mode="dropdown"
            >
              {DEPARTAMENTOS.map((d) => (
                <Picker.Item key={d} label={d} value={d} style={{ fontSize: 15 }} />
              ))}
            </Picker>
          </View>

          <Text variant="titleMedium" style={styles.label}>
            Reducción de stock: {reduccion}%
          </Text>
          <Slider
            minimumValue={0}
            maximumValue={100}
            step={5}
            value={reduccion}
            disabled={ocupado}
            onValueChange={value => { setReduccion(value); setResultado(null); }}
            minimumTrackTintColor="#d9534f"
            thumbTintColor="#003366"
          />

          <Text variant="titleMedium" style={styles.label}>
            Aumento de casos de anemia severa: {incremento}%
          </Text>
          <Slider
            minimumValue={0}
            maximumValue={200}
            step={10}
            value={incremento}
            disabled={ocupado}
            onValueChange={value => { setIncremento(value); setResultado(null); }}
            minimumTrackTintColor="#f0ad4e"
            thumbTintColor="#003366"
          />

          <Button
            mode="contained"
            onPress={ejecutar}
            loading={loading}
            disabled={ocupado}
            buttonColor="#003366"
            style={{ marginTop: 16 }}
          >
            {loading ? "Consultando datos…" : "Simular"}
          </Button>
          {loading && <Text>La primera consulta puede tardar un minuto mientras se reactiva la base.</Text>}
        </Card.Content>
      </Card>

      {resultado && (
        <>
          <Card style={styles.card} mode="outlined">
            <Card.Content>
              <Text variant="titleLarge" style={{ color: '#003366', fontWeight: 'bold' }}>
                Resultado del escenario
              </Text>
              <Text style={{ marginTop: 6 }}>
                EESSs evaluados: {resultado.eess_evaluados} · En zona crítica:{' '}
                <Text style={{ color: '#d9534f', fontWeight: 'bold' }}>
                  {resultado.eess_criticos}
                </Text>{' '}
                (umbral {resultado.umbral_meses} meses)
              </Text>
              <Divider style={{ marginVertical: 10 }} />
              {resultado.criticos.slice(0, 15).map((c, i) => (
                <View key={`${c.codigo_renipress}-${i}`} style={styles.critico}>
                  <Text variant="bodyMedium" numberOfLines={1} style={{ flex: 1 }}>
                    {c.establecimiento}
                  </Text>
                  <Text style={{ color: '#d9534f', fontWeight: 'bold' }}>
                    {c.meses_cobertura_actual} → {c.meses_cobertura_sim} meses
                  </Text>
                </View>
              ))}
              {resultado.eess_criticos > 15 && (
                <Text style={{ color: '#666', marginTop: 4 }}>
                  … y {resultado.eess_criticos - 15} más
                </Text>
              )}
              {requiereToken && (
                <TextInput
                  label="Token de acceso para enviar la alerta"
                  value={token}
                  onChangeText={setToken}
                  secureTextEntry
                  autoCapitalize="none"
                  autoCorrect={false}
                  disabled={ocupado}
                />
              )}
              <Button
                mode="contained-tonal"
                onPress={enviarAlerta}
                loading={enviando}
                icon="email-alert"
                style={{ marginTop: 12 }}
                disabled={ocupado || resultado.eess_criticos === 0 || (requiereToken && !token.trim())}
              >
                Enviar alerta por email
              </Button>
            </Card.Content>
          </Card>

          {/* Card estilo mensaje de IA con la recomendación de Gemini */}
          <Card style={[styles.card, styles.iaCard]} mode="outlined">
            <Card.Content>
              <View style={styles.iaHeader}>
                <Text style={styles.iaAvatar}>✨</Text>
                <Text variant="titleMedium" style={{ color: '#003366', fontWeight: 'bold' }}>
                  Analista IA (Gemini)
                </Text>
              </View>
              {/* Se renderiza el Markdown de Gemini (###, **, listas) en vez de
                  mostrar los símbolos crudos. */}
              <Markdown>{resultado.recomendacion_gemini}</Markdown>
            </Card.Content>
          </Card>
        </>
      )}

      {/* Gemini tarda unos segundos: se avisa mientras carga en vez de dejar la
          pantalla en blanco tras pulsar Simular. */}
      {loading && !resultado && (
        <Card style={styles.card} mode="outlined">
          <Card.Content style={styles.cargando}>
            <ActivityIndicator color="#003366" />
            <Text style={{ color: '#666', marginTop: 8 }}>
              Simulando el escenario y consultando al analista IA…
            </Text>
          </Card.Content>
        </Card>
      )}

      <Snackbar visible={!!snack} onDismiss={() => setSnack(null)} duration={4000}>
        {snack ?? ''}
      </Snackbar>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, padding: 12, backgroundColor: '#f4f6f9' },
  card: { marginBottom: 12, backgroundColor: '#fff' },
  label: { color: '#003366', marginTop: 12 },
  // Altura fija y overflow:hidden -> el texto del Picker no se corta ni desborda.
  pickerBox: {
    borderWidth: 1,
    borderColor: '#ccc',
    borderRadius: 6,
    marginTop: 4,
    height: 52,
    justifyContent: 'center',
    overflow: 'hidden',
  },
  picker: { height: 52, color: '#0F1419' },
  critico: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    paddingVertical: 4,
    gap: 8,
  },
  cargando: { alignItems: 'center', paddingVertical: 20 },
  iaCard: { backgroundColor: '#eef3fa', borderColor: '#003366' },
  iaHeader: { flexDirection: 'row', alignItems: 'center', marginBottom: 8, gap: 8 },
  iaAvatar: { fontSize: 20 },
});
