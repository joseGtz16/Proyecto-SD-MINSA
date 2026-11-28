/**
 * Markdown.tsx — Renderiza la respuesta de Gemini (Markdown) con estilos nativos.
 * Antes se mostraba el texto crudo con los símbolos ### y ** a la vista.
 */
import React from 'react';
import { StyleSheet, View } from 'react-native';
import { Text } from 'react-native-paper';
import { Bloque, parseMarkdown, Segmento } from '../lib/markdown';

function Linea({ segmentos, style }: { segmentos: Segmento[]; style?: any }) {
  return (
    <Text style={style}>
      {segmentos.map((s, i) => (
        <Text key={i} style={s.negrita ? styles.negrita : undefined}>
          {s.texto}
        </Text>
      ))}
    </Text>
  );
}

export default function Markdown({ children }: { children: string }) {
  const bloques: Bloque[] = parseMarkdown(children);
  return (
    <View>
      {bloques.map((b, i) => {
        switch (b.tipo) {
          case 'titulo':
            return (
              <Linea
                key={i}
                segmentos={b.segmentos}
                style={[styles.titulo, b.nivel === 1 ? styles.h1 : b.nivel === 2 ? styles.h2 : styles.h3]}
              />
            );
          case 'vineta':
            return (
              <View key={i} style={styles.itemRow}>
                <Text style={styles.bullet}>•</Text>
                <Linea segmentos={b.segmentos} style={styles.itemTexto} />
              </View>
            );
          case 'numerada':
            return (
              <View key={i} style={styles.itemRow}>
                <Text style={styles.numero}>{b.indice}.</Text>
                <Linea segmentos={b.segmentos} style={styles.itemTexto} />
              </View>
            );
          default:
            return <Linea key={i} segmentos={b.segmentos} style={styles.parrafo} />;
        }
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  negrita: { fontWeight: '700', color: '#0F1419' },
  titulo: { color: '#B71C1C', fontWeight: '700', marginTop: 10, marginBottom: 4 },
  h1: { fontSize: 17 },
  h2: { fontSize: 15 },
  h3: { fontSize: 14 },
  parrafo: { fontSize: 13, color: '#374151', lineHeight: 20, marginBottom: 6 },
  itemRow: { flexDirection: 'row', marginBottom: 4, paddingLeft: 4 },
  bullet: { fontSize: 13, color: '#D32F2F', marginRight: 8, lineHeight: 20 },
  numero: { fontSize: 13, color: '#D32F2F', fontWeight: '700', marginRight: 8, lineHeight: 20, minWidth: 18 },
  itemTexto: { flex: 1, fontSize: 13, color: '#374151', lineHeight: 20 },
});
