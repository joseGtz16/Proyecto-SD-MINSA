/**
 * MINSA Alertas — App móvil (Expo Go, local).
 * 3 pantallas: Alertas, Simulador, Predicciones.
 * Se conecta a la API Lambda vía API Gateway (EXPO_PUBLIC_API_URL) —
 * NUNCA directamente a Redshift.
 */
import { createBottomTabNavigator } from '@react-navigation/bottom-tabs';
import { NavigationContainer } from '@react-navigation/native';
import { StatusBar } from 'expo-status-bar';
import React, { useEffect } from 'react';
import { Text } from 'react-native';
import { MD3LightTheme, PaperProvider } from 'react-native-paper';

import { setupNotifications } from './lib/notifications';
import { conectarAlertasEnVivo } from './lib/realtime';
import AlertasScreen from './screens/AlertasScreen';
import PrediccionesScreen from './screens/PrediccionesScreen';
import SimuladorScreen from './screens/SimuladorScreen';

const Tab = createBottomTabNavigator();

const theme = {
  ...MD3LightTheme,
  colors: {
    ...MD3LightTheme.colors,
    primary: '#D32F2F', // rojo institucional MINSA
    secondaryContainer: '#FDECEA', // fondo suave
    background: '#F7F8FA',
    surface: '#FFFFFF',
    outline: '#EEF0F3',
    onSurface: '#0F1419', // texto primario
    onSurfaceVariant: '#4B5563', // texto secundario
  },
};

const icon =
  (emoji: string) =>
  ({ color }: { color: string }) => <Text style={{ fontSize: 18, color }}>{emoji}</Text>;

export default function App() {
  useEffect(() => {
    // Setup de permisos de notificaciones push locales (una vez al arrancar)
    setupNotifications();
    // Nube privada: alertas empujadas por el realtime-gateway (no-op sin EXPO_PUBLIC_WS_URL)
    return conectarAlertasEnVivo();
  }, []);

  return (
    <PaperProvider theme={theme}>
      <NavigationContainer>
        <StatusBar style="dark" />
        <Tab.Navigator
          screenOptions={{
            headerStyle: { backgroundColor: '#FFFFFF' },
            headerTintColor: '#D32F2F',
            headerTitleStyle: { fontWeight: '700' },
            tabBarActiveTintColor: '#D32F2F',
          }}
        >
          <Tab.Screen
            name="Alertas"
            component={AlertasScreen}
            options={{ title: 'MINSA — Alertas', tabBarIcon: icon('🚨') }}
          />
          <Tab.Screen
            name="Simulador"
            component={SimuladorScreen}
            options={{ title: 'MINSA — Simulador', tabBarIcon: icon('🎛️') }}
          />
          <Tab.Screen
            name="Predicciones"
            component={PrediccionesScreen}
            options={{ title: 'MINSA — Predicciones ML', tabBarIcon: icon('📊') }}
          />
        </Tab.Navigator>
      </NavigationContainer>
    </PaperProvider>
  );
}
