# Dashboard Streamlit público

Enlace: https://overshoot-numbly-canon.ngrok-free.dev
Contraseña: `STREAMLIT_PASSWORD` en el `.env` local (no se versiona).

Se desplegó a mano el 15/12/2026, fuera de Terraform y de GitHub Actions.

| Pieza | Dónde |
|---|---|
| Contenedores `streamlit` y `ngrok` | EC2 `minsa-airflow`, `/home/ubuntu/minsa-dashboard` |
| Usuario de solo lectura `minsa_lector` | Redshift. Además se revocó `CREATE ON SCHEMA public FROM PUBLIC` |
| Límite de 16 RPU-hora por día (desactiva consultas al superarlo) | Redshift, id `d3560088-f963-4c12-bf73-cf0ef375c804` |
| Bloqueo de credenciales IAM de la EC2 | servicio `minsa-dashboard-fw` |

El enlace solo funciona con la EC2 encendida. La página «Pipeline distribuido» está oculta porque requiere la nube privada.

## Comprobar o reiniciar (en la EC2, por Session Manager)

```bash
cd /home/ubuntu/minsa-dashboard
sudo docker compose ps
sudo docker compose restart
```

## Retirar todo

```bash
# en la EC2
cd /home/ubuntu/minsa-dashboard && sudo docker compose down --rmi local
sudo systemctl disable --now minsa-dashboard-fw
sudo iptables -D DOCKER-USER -s 172.30.50.0/24 -d 169.254.169.254 -j DROP
sudo rm /etc/systemd/system/minsa-dashboard-fw.service
sudo rm -r /home/ubuntu/minsa-dashboard
```

```powershell
# en tu PC
aws redshift-serverless delete-usage-limit --region us-east-1 --usage-limit-id d3560088-f963-4c12-bf73-cf0ef375c804
```

En Redshift, como administrador: `REVOKE ALL ON ALL TABLES IN SCHEMA public FROM minsa_lector;`, `ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE SELECT ON TABLES FROM minsa_lector;`, `REVOKE USAGE ON SCHEMA public FROM minsa_lector;` y `DROP USER minsa_lector;`.
