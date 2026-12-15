# GCP Commercial Demo

Demo local de Guest Communication Platform para presentar los flujos operativos en Streamlit. Incluye dos propiedades y reservas ficticias.

## Ejecutar en Windows

Desde este repositorio, con Python 3.12:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Abre [Streamlit local](http://127.0.0.1:8501) y selecciona **Sign in** con la cuenta ficticia precargada. La aplicación escucha en la interfaz local y la telemetría de Streamlit está desactivada.

## Recorrido de presentación

1. Abre **Dashboard** y revisa los movimientos y cifras del día.
2. En **Template Studio**, ajusta una plantilla y abre la vista previa PDF. En **Guest Letters**, selecciona **Today** u otro rango con reservas y abre una. En **Confirmation Letters**, elige una reserva o cancelación en la lista de llegadas. Genera el DOCX, prepara el PDF y simula el correo. Selecciona varias reservas para ver la simulación por lote.
3. En **Guest SMS**, selecciona las filas de salida, revisa la personalización y confirma el envío simulado. Cambia al día actual para ver un caso de exclusión ficticia.
4. En **Guest Folios**, busca el folio **196991** para ver el PDF y simular la entrega, o **196992** para la vista de diagnóstico. Verifica el envío simulado en **Folio Delivery Tracking**. En **Registration Cards**, genera la tarjeta, simula la invitación y abre el formulario local. Completa la información con datos ficticios y usa el nombre del huésped ficticio para firmar.
5. En **Guest Transportation**, guarda notas y exporta el Daily Planner a PDF o XLSX. **Reports** conserva el catálogo de informes y la exportación PDF.
6. Revisa **Document History** y cambia de propiedad para ver el aislamiento. **Administration** permite editar el listado de personal simulado.

## Alcance

Las vistas parten de GCP Core, revisión `43cc0533`. Se reutilizan la pantalla de acceso, navegación, filtros y lista de reservas, editor HTML/CSS/JS de Template Studio y administración. Folios y confirmaciones siguen las vistas de Sandy Lane. El formulario de prerregistro reutiliza los campos, consentimientos y firma manuscrita del proyecto fuente y se abre como pantalla independiente dentro de la sesión de demo.

Los adaptadores de esta demo trabajan con fixtures y memoria de sesión. Solo se producen archivos al descargar documentos. El cierre de sesión descarta los cambios. Las entregas de SMS y correo se registran como simuladas. La aplicación funciona sin base de datos, secretos, Supabase, OHIP, Twilio, Cloud Run ni servicios productivos.

## Pruebas

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
