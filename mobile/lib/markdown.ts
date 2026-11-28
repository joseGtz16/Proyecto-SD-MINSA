/**
 * markdown.ts — Parser ligero de Markdown a "bloques" para renderizar en móvil.
 *
 * React Native no renderiza Markdown nativamente, así que la respuesta de Gemini
 * (que usa ###, **, listas) se mostraba con los símbolos crudos. Este parser
 * convierte el texto en una lista de bloques tipados que <Markdown/> pinta con
 * estilos. Cubre lo que Gemini realmente produce: encabezados, negritas, viñetas
 * y listas numeradas. No pretende ser un parser completo de CommonMark.
 *
 * Se separa del componente para poder testear la lógica sin renderizar (ver
 * scripts de test).
 */

export type Segmento = { texto: string; negrita: boolean };

export type Bloque =
  | { tipo: 'titulo'; nivel: 1 | 2 | 3; segmentos: Segmento[] }
  | { tipo: 'parrafo'; segmentos: Segmento[] }
  | { tipo: 'vineta'; segmentos: Segmento[] }
  | { tipo: 'numerada'; indice: number; segmentos: Segmento[] };

/** Parte una línea en segmentos, resolviendo **negrita** y __negrita__. */
export function parseInline(texto: string): Segmento[] {
  const segmentos: Segmento[] = [];
  // Divide por **...** o __...__ conservando los delimitadores.
  const partes = texto.split(/(\*\*[^*]+\*\*|__[^_]+__)/g);
  for (const parte of partes) {
    if (!parte) continue;
    const negrita = /^(\*\*|__).*(\*\*|__)$/.test(parte);
    const limpio = negrita ? parte.replace(/^(\*\*|__)|(\*\*|__)$/g, '') : parte;
    // Elimina cualquier * suelto residual (Gemini a veces usa * simple).
    segmentos.push({ texto: limpio.replace(/\*/g, ''), negrita });
  }
  return segmentos.length ? segmentos : [{ texto: texto.replace(/\*/g, ''), negrita: false }];
}

/** Convierte un texto Markdown en bloques renderizables. */
export function parseMarkdown(md: string): Bloque[] {
  const bloques: Bloque[] = [];
  const lineas = (md ?? '').replace(/\r\n/g, '\n').split('\n');

  for (const cruda of lineas) {
    const linea = cruda.trim();
    if (!linea) continue;

    // Encabezados: #, ##, ###
    const h = linea.match(/^(#{1,3})\s+(.*)$/);
    if (h) {
      bloques.push({
        tipo: 'titulo',
        nivel: h[1].length as 1 | 2 | 3,
        segmentos: parseInline(h[2]),
      });
      continue;
    }

    // Lista numerada: "1. texto"
    const num = linea.match(/^(\d+)[.)]\s+(.*)$/);
    if (num) {
      bloques.push({
        tipo: 'numerada',
        indice: parseInt(num[1], 10),
        segmentos: parseInline(num[2]),
      });
      continue;
    }

    // Viñeta: "- texto" o "* texto" o "• texto"
    const vin = linea.match(/^[-*•]\s+(.*)$/);
    if (vin) {
      bloques.push({ tipo: 'vineta', segmentos: parseInline(vin[1]) });
      continue;
    }

    bloques.push({ tipo: 'parrafo', segmentos: parseInline(linea) });
  }

  return bloques;
}
