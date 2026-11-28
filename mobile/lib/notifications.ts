/**
 * Notificaciones push LOCALES (expo-notifications).
 * No requieren servidor de push ni credenciales FCM/APNs: se generan en el
 * dispositivo tras recibir la respuesta del simulador.
 */
import * as Device from 'expo-device';
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';

// Mostrar la notificación aunque la app esté en primer plano
Notifications.setNotificationHandler({
  handleNotification: async () => ({
    shouldShowAlert: true,
    shouldPlaySound: true,
    shouldSetBadge: false,
    shouldShowBanner: true,
    shouldShowList: true,
  }),
});

/** Setup completo de permisos. Llamar una vez al arrancar la app. */
export async function setupNotifications(): Promise<boolean> {
  if (Platform.OS === 'android') {
    await Notifications.setNotificationChannelAsync('alertas-minsa', {
      name: 'Alertas MINSA',
      importance: Notifications.AndroidImportance.HIGH,
      vibrationPattern: [0, 250, 250, 250],
      lightColor: '#003366',
    });
  }

  if (!Device.isDevice) {
    console.warn('[MINSA] Las notificaciones requieren un dispositivo físico (Expo Go).');
    return false;
  }

  const { status: existing } = await Notifications.getPermissionsAsync();
  let status = existing;
  if (existing !== 'granted') {
    const req = await Notifications.requestPermissionsAsync();
    status = req.status;
  }
  if (status !== 'granted') {
    console.warn('[MINSA] Permiso de notificaciones denegado.');
    return false;
  }
  return true;
}

/** Notificación local tras una simulación con EESSs críticos. */
export async function notificarSimulacionCritica(
  eessCriticos: number,
  departamento: string
): Promise<void> {
  if (eessCriticos <= 0) return;
  await Notifications.scheduleNotificationAsync({
    content: {
      title: '🚨 Alerta MINSA',
      body: `Alerta MINSA: ${eessCriticos} establecimientos en zona crítica en ${departamento}`,
      sound: true,
      ...(Platform.OS === 'android' ? { channelId: 'alertas-minsa' } : {}),
    },
    trigger: null, // inmediata
  });
}
