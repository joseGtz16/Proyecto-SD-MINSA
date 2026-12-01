"""
utils/alertas_ses.py
Módulo de notificaciones automáticas mediante AWS SES para Apache Airflow.
Soporta alertas de éxito (on_success_callback) y de fallo (on_failure_callback).
"""
import os
import boto3

# -------------------------------------------------------------
# CONFIGURACIÓN GLOBAL: Correos verificados en tu Sandbox de SES
# -------------------------------------------------------------
SENDER = os.getenv("SES_SENDER", "remitente-verificado@example.com")
RECIPIENT = os.getenv("SES_RECIPIENT", "destinatario@example.com")


def _enviar_correo_ses(subject: str, html_body: str):
    """
    Motor interno privado para inicializar el cliente y despachar el correo por SES.
    """
    aws_region = os.getenv('AWS_DEFAULT_REGION', 'us-east-1')

    ses_client = boto3.client(
        'ses',
        region_name=aws_region
    )

    try:
        response = ses_client.send_email(
            Source=SENDER,
            Destination={
                'ToAddresses': [RECIPIENT],
            },
            Message={
                'Subject': {
                    'Data': subject,
                    'Charset': 'UTF-8'
                },
                'Body': {
                    'Html': {
                        'Data': html_body,
                        'Charset': 'UTF-8'
                    }
                }
            }
        )
        print(f"Notificación SES despachada con éxito. MessageId: {response['MessageId']}")
    except Exception as e:  # noqa: BLE001 -- una alerta fallida no debe romper el DAG; se registra
        print(f"Error crítico interactuando con AWS SES: {e}")


def enviar_alerta_exito_ses_html(context):
    """
    Callback para Airflow (on_success_callback) que genera una plantilla
    verde institucional cuando el pipeline termina correctamente.
    """
    ti = context.get('task_instance')
    execution_date = context.get('execution_date')
    fecha_formateada = execution_date.strftime('%Y-%m-%d %H:%M:%S') if execution_date else "N/A"

    html_body = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="UTF-8">
        <style>
            body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; color: #333333; background-color: #f4f6f9; margin: 0; padding: 20px; }}
            .card {{ max-width: 600px; margin: 0 auto; background: #ffffff; border-radius: 8px; overflow: hidden; box-shadow: 0 4px 10px rgba(0,0,0,0.08); border-top: 5px solid #28a745; /* Verde de éxito */ }}
            .header {{ background-color: #003366; color: #ffffff; padding: 20px; text-align: center; }}
            .header h1 {{ margin: 0; font-size: 20px; letter-spacing: 1px; }}
            .content {{ padding: 25px; }}
            .status-badge {{ display: inline-block; background-color: #d4edda; color: #155724; padding: 6px 12px; border-radius: 4px; font-weight: bold; font-size: 14px; margin-bottom: 20px; }}
            .table-info {{ width: 100%; border-collapse: collapse; margin-bottom: 25px; }}
            .table-info th, .table-info td {{ padding: 12px; text-align: left; border-bottom: 1px solid #eeeeee; }}
            .table-info th {{ background-color: #f8f9fa; color: #555555; width: 30%; }}
            .success-box {{ background-color: #f8f9fa; color: #2b542c; padding: 15px; border-radius: 5px; font-size: 14px; line-height: 1.5; border-left: 5px solid #28a745; }}
            .footer {{ background-color: #f8f9fa; text-align: center; padding: 15px; font-size: 12px; color: #777777; border-top: 1px solid #eeeeee; }}
        </style>
    </head>
    <body>
        <div class="card">
            <div class="header">
                <h1>MINSA - PLATAFORMA DE DATOS</h1>
            </div>
            <div class="content">
                <div class="status-badge">✓ PIPELINE COMPLETADO EXITOSAMENTE</div>
                
                <p>Estimado equipo de Data Engineering, se informa que el proceso automatizado de la capa analítica ha culminado sin interrupciones:</p>
                
                <table class="table-info">
                    <tr>
                        <th>DAG / Pipeline:</th>
                        <td>{ti.dag_id}</td>
                    </tr>
                    <tr>
                        <th>Última Tarea:</th>
                        <td><strong>{ti.task_id}</strong></td>
                    </tr>
                    <tr>
                        <th>Fecha Ejecución:</th>
                        <td>{fecha_formateada}</td>
                    </tr>
                </table>
                
                <h3 style="color: #333; margin-bottom: 10px;">Resumen de Operación:</h3>
                <div class="success-box">
                    Las fuentes autorizadas (<strong>SIEN_HIS</strong>, <strong>RENIPRESS</strong> y <strong>CIE-10</strong>) han sido validadas e integradas de manera eficiente. El estado incremental en S3 (<code>state.json</code>) y las bitácoras de auditoría han quedado actualizados correctamente.
                </div>
            </div>
            <div class="footer">
                Este es un mensaje automático generado por Apache Airflow.<br>
                © {execution_date.year if execution_date else 2026} Ministerio de Salud - Oficina de TI.
            </div>
        </div>
    </body>
    </html>
    """
    subject = f"✅ [ÉXITO] Pipeline MINSA completado: {ti.dag_id}"
    _enviar_correo_ses(subject, html_body)


def enviar_alerta_ses_html(context):
    """
    Callback para Airflow (on_failure_callback) que genera una plantilla
    roja institucional en caso de excepciones o fallos.
    """
    ti = context.get('task_instance')
    exception = context.get('exception')
    execution_date = context.get('execution_date')
    fecha_formateada = execution_date.strftime('%Y-%m-%d %H:%M:%S') if execution_date else "N/A"

    html_body = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="UTF-8">
        <style>
            body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; color: #333333; background-color: #f4f6f9; margin: 0; padding: 20px; }}
            .card {{ max-width: 600px; margin: 0 auto; background: #ffffff; border-radius: 8px; overflow: hidden; box-shadow: 0 4px 10px rgba(0,0,0,0.08); border-top: 5px solid #d9534f; /* Rojo de alerta */ }}
            .header {{ background-color: #003366; color: #ffffff; padding: 20px; text-align: center; }}
            .header h1 {{ margin: 0; font-size: 20px; letter-spacing: 1px; }}
            .content {{ padding: 25px; }}
            .status-badge {{ display: inline-block; background-color: #f2dede; color: #a94442; padding: 6px 12px; border-radius: 4px; font-weight: bold; font-size: 14px; margin-bottom: 20px; }}
            .table-info {{ width: 100%; border-collapse: collapse; margin-bottom: 25px; }}
            .table-info th, .table-info td {{ padding: 12px; text-align: left; border-bottom: 1px solid #eeeeee; }}
            .table-info th {{ background-color: #f8f9fa; color: #555555; width: 30%; }}
            .error-box {{ background-color: #272822; color: #f8f8f2; padding: 15px; border-radius: 5px; font-family: 'Courier New', Courier, monospace; font-size: 13px; overflow-x: auto; white-space: pre-wrap; border-left: 5px solid #d9534f; }}
            .footer {{ background-color: #f8f9fa; text-align: center; padding: 15px; font-size: 12px; color: #777777; border-top: 1px solid #eeeeee; }}
        </style>
    </head>
    <body>
        <div class="card">
            <div class="header">
                <h1>MINSA - PLATAFORMA DE DATOS</h1>
            </div>
            <div class="content">
                <div class="status-badge">⚠️ ERROR EN PIPELINE DE INGESTA</div>
                
                <p>Estimado equipo de Data Engineering, se ha detectado una interrupción en la ejecución del proceso automatizado:</p>
                
                <table class="table-info">
                    <tr>
                        <th>DAG / Pipeline:</th>
                        <td>{ti.dag_id}</td>
                    </tr>
                    <tr>
                        <th>Tarea Afectada:</th>
                        <td><strong>{ti.task_id}</strong></td>
                    </tr>
                    <tr>
                        <th>Fecha Ejecución:</th>
                        <td>{fecha_formateada}</td>
                    </tr>
                </table>
                
                <h3 style="color: #333; margin-bottom: 10px;">Detalle Técnico del Error:</h3>
                <div class="error-box">{exception}</div>
            </div>
            <div class="footer">
                Este es un mensaje automático generado por Apache Airflow.<br>
                © {execution_date.year if execution_date else 2026} Ministerio de Salud - Oficina de TI.
            </div>
        </div>
    </body>
    </html>
    """
    subject = f"🚨 [FALLO] Pipeline MINSA: {ti.task_id}"
    _enviar_correo_ses(subject, html_body)