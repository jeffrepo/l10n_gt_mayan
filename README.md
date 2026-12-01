# Mayan: crédito y permisos del POS — Odoo 18

Módulo `l10n_gt_mayan`, rama `18.0`, versión `18.0.2.1.1`.

## Estado de crédito en la ficha del cliente

La pestaña **Crédito Mayan** muestra, para la compañía seleccionada:

- **Crédito bloqueado**: si está marcado, el POS impide nuevas ventas al cliente.
- **Motivo**: facturas que quedaron pendientes fuera del plazo mensual.
- **Saldo pendiente fuera de plazo**: saldo de esas facturas, en la moneda de la compañía.
- Fecha de la última revisión automática.
- Si existe un desbloqueo manual, quién lo autorizó, cuándo y la siguiente revisión prevista.

El estado se guarda por cliente comercial y compañía. Los contactos del mismo
cliente comparten el estado; las deudas de una compañía no bloquean otra. El campo
visible refleja ese estado guardado y no consulta facturas al abrir la ficha.

## Grupo autorizado y desbloqueo

Asignar explícitamente el grupo **Mayan: gestión de crédito** a los usuarios
responsables desde **Ajustes > Usuarios y compañías > Usuarios**. El grupo aparece
en la categoría Contabilidad y no se asigna automáticamente a los cajeros.

Solo ese grupo puede consultar la pestaña y sus campos, también por lectura RPC o
exportación. El modelo que guarda los estados tiene acceso de lectura exclusivo
para el grupo y una regla por compañías permitidas. La escritura directa del estado
está restringida; se usa el botón **Desbloquear crédito**.

El botón pone **Crédito bloqueado = False** aun cuando existan facturas pendientes.
Conserva el motivo y el saldo de la última revisión y registra al usuario que lo
autorizó. El permiso de crédito permite esa acción sin conceder permisos contables
ni permiso general para modificar contactos.

El desbloqueo dura **hasta la siguiente revisión programada**. Si en esa revisión
continúa habiendo saldo fuera de plazo, el campo vuelve a `True`. Si se pagó y
concilió todo el saldo que provocaba el bloqueo, queda en `False` y se limpian el
motivo y el saldo. El pago se refleja en el estado en la siguiente revisión; el
grupo autorizado puede desbloquear antes si corresponde.

Los permisos normales de superusuario y administración técnica de Odoo siguen
aplicando. El motivo y el saldo no se publican en el chatter del contacto.

## Revisiones automáticas

Se crean dos acciones programadas diarias, activas por defecto:

| Acción | Hora de Guatemala | Hora UTC almacenada en Odoo |
| --- | --- | --- |
| Revisar crédito de socios — mediodía | 12:00 p. m. | 18:00 |
| Revisar crédito de socios — noche | 11:59 p. m. | 05:59 del día siguiente |

Ambas llaman al mismo proceso. Se revisan todos los contactos marcados **¿Es socio?**
(`es_socio`), incluidos los archivados, agrupados por cliente comercial y compañía.
Un cliente sin esa marca ni contactos socios no se incorpora al bloqueo automático.
Los socios nuevos se incorporan en la siguiente revisión. Si deja de ser socio,
su bloqueo automático se limpia en la siguiente revisión.

Odoo procesa lotes de 250 estados y continúa los lotes pendientes mediante su
mecanismo de progreso de tareas. No se vuelve a revisar el mismo estado dentro de
la misma franja. Las dos tareas y el desbloqueo se coordinan para evitar que una
tarea atrasada sobrescriba una autorización nueva. Un desbloqueo concedido después
de iniciada una franja se conserva hasta la siguiente.

Los horarios son los previstos: los trabajadores de cron deben estar activos y
pueden introducir demoras si el servidor está detenido u ocupado. No se necesita
una automatización externa ni un cron del sistema operativo.

**Cambio de mes:** con estos dos horarios, las facturas de septiembre pasan a
bloquear en la revisión de las **12:00 p. m. del 1 de noviembre**, si siguen sin
pagar. La revisión del 31 de octubre a las 11:59 p. m. todavía corresponde a octubre.
No se programa una revisión adicional a medianoche.

## Regla mensual

Las facturas de un mes se pueden pagar durante todo el mes siguiente. En las
revisiones del segundo mes posterior se bloquea si conservan saldo.

| Fecha de factura | Último día del plazo | Primera revisión que puede bloquear |
| --- | --- | --- |
| 1, 5, 10 o 30 de septiembre de 2026 | 31 de octubre de 2026 | 1 de noviembre, 12:00 p. m. |
| Cualquier día de octubre de 2026 | 30 de noviembre de 2026 | 1 de diciembre, 12:00 p. m. |
| Cualquier día de diciembre de 2026 | 31 de enero de 2027 | 1 de febrero, 12:00 p. m. |
| Cualquier día de enero de 2028 | 29 de febrero de 2028 | 1 de marzo, 12:00 p. m. |

Se usa `invoice_date`, fecha de emisión, y la fecha de Guatemala. No se usan 60 días,
`invoice_date_due` ni `fecha_estado_cuenta`; no se modifican vencimientos contables.

Solo se consideran facturas de cliente publicadas con saldo positivo, incluidos
pagos parciales. Se excluyen borradores, cancelaciones, facturas de proveedor y
notas de crédito. Las notas de crédito y los pagos reducen el saldo cuando se
aplican y concilian con las facturas. El importe total usa `amount_residual_signed`
en la moneda de la compañía; el detalle muestra cada factura en su moneda original.

## Comportamiento del POS

El POS **solo consulta el campo de bloqueo guardado**, sin volver a buscar facturas:

- Al seleccionar al cliente desde la lista, incluso con el pedido vacío.
- Al identificar al cliente mediante su código de barras.
- Al enviar la comanda.
- Al pulsar **Pagar**.
- Antes de solicitar un pago electrónico.
- Al validar y finalizar la venta.
- En el servidor, antes de confirmar la venta.

`True` bloquea; `False` permite continuar con las validaciones normales de Odoo,
aunque el motivo o el saldo pendiente todavía existan por un desbloqueo autorizado.
Los cajeros reciben un aviso genérico y la decisión de bloqueo, sin facturas,
importes, motivo financiero ni datos de la persona que autorizó el desbloqueo.

Si el cliente está bloqueado, se muestra el aviso y no se asigna al pedido. La lista
permanece abierta para elegir otro cliente y se conserva el cliente anterior.
La misma comprobación se aplica después de crear o editar un contacto desde la lista.
No se cargan saldos ni motivos financieros en el listado de clientes.

Se consulta el estado en cada intento para reconocer cambios sin reiniciar el POS.
Un desbloqueo autorizado permite seleccionarlo en el siguiente intento. Una respuesta
atrasada no puede asignar un cliente después de cerrar el selector, cambiar de pedido
o seleccionar otro cliente.
La consulta requiere conexión; una respuesta inválida o un error no autoriza la
venta. El endpoint antiguo `account.move.get_last_invoice` también consulta el
estado guardado, para que una pestaña anterior no vuelva a bloquear por facturas.

Se conservan las devoluciones puras, las cancelaciones de comandas y los borradores.
Una orden mixta con productos nuevos requiere autorización aunque el total sea
negativo. Las ventas sin cliente identificado mantienen el comportamiento estándar.
El control aplica a cualquier forma de pago, no solo al método «a crédito».

El permiso existente **Permitir eliminar línea** para empleados se mantiene.

## Instalación y actualización

La versión `18.0.2.1.1` corrige el error de carga `KeyError: 'credit_access'`.
Odoo determina el modelo destino de una importación CSV por el nombre del
archivo; los permisos ahora se cargan desde `security/ir.model.access.csv`,
después del grupo de crédito. Se conserva el mismo identificador del permiso
y el acceso de solo lectura para **Mayan: gestión de crédito**.

1. Actualizar el submódulo `l10n_gt_mayan` del repositorio padre a este commit de la
   rama `18.0`. Cambiar únicamente la rama en `.gitmodules` no cambia el commit.
2. El módulo ahora declara dependencia de **Mayan Golf Club** (`mayangolf`), que
   proporciona la marca `es_socio` usada para las revisiones.
3. Reiniciar Odoo para cargar el Python, actualizar el módulo y volver a abrir el
   POS en todas las terminales, recargando sin caché.
4. Asignar **Mayan: gestión de crédito** a los usuarios que puedan ver y desbloquear.
5. Verificar las dos tareas en **Ajustes > Técnico > Automatización > Acciones
   planificadas**, comprobando su zona horaria y que estén activas.

Con el servicio detenido y los parámetros habituales de conexión y addons:

```bash
odoo-bin -d NOMBRE_BD -u l10n_gt_mayan --stop-after-init
```

Para la primera instalación se usa `-i` en lugar de `-u`. Después, iniciar el servicio.
Al instalar o actualizar, se inicializan los estados faltantes con la regla mensual,
para no dejar desbloqueados a los socios existentes hasta el primer cron. Los
estados ya existentes y sus desbloqueos no se reinicializan al actualizar.

El commit y push no actualizan el submódulo padre ni la base de datos de producción.

## Pruebas

Sin base de datos:

```bash
python3 tests/test_credit_standalone.py
ODOO_SOURCE_DIR=/ruta/al/codigo/odoo18 node --test tests/credit.test.mjs
```

Las pruebas Python ejecutan los métodos reales con un adaptador del ORM en memoria.
Las pruebas JavaScript ejecutan métodos oficiales de Odoo 18 y los parches con
dobles para red, diálogos y dispositivos. Node.js 20 o posterior.

Para validar permisos, invalidación del campo, contactos y compañías con el ORM y
PostgreSQL reales, se incluyen pruebas de integración:

```bash
odoo-bin -d BASE_PRUEBAS -u l10n_gt_mayan --test-enable \
  --test-tags /l10n_gt_mayan --stop-after-init
```

Antes de usarlo en producción, comprobar en la base de pruebas:

1. Un usuario sin el grupo no puede ver los campos ni desbloquear mediante RPC.
2. El grupo ve motivo/saldo y puede desbloquear un socio con deuda; el POS permite vender.
3. La siguiente franja vuelve a bloquear si la deuda persiste, o limpia el bloqueo si se pagó.
4. Dos compañías y contactos del mismo socio muestran el estado correspondiente.
5. El cajero solo ve el aviso genérico, sin importes ni detalles de facturas.
6. Se mantienen los bloqueos de comanda, cobro, terminal y confirmación del servidor.
7. El servidor procesa todos los lotes, incluso con más de 250 socios.
8. Con un pedido vacío, intentar seleccionar un socio bloqueado desde la lista y
   mediante su código de barras: no debe asignarse. Desbloquearlo y volver a intentar:
   debe poder seleccionarse sin reiniciar el POS.
9. Durante una consulta lenta, cerrar el selector o cambiar de cliente: la respuesta
   anterior no debe modificar el pedido.

Referencias oficiales:

- [Progreso y ejecución de acciones programadas de Odoo 18](https://github.com/odoo/odoo/blob/18.0/odoo/addons/base/models/ir_cron.py).
- [Flujo del POS](https://github.com/odoo/odoo/blob/18.0/addons/point_of_sale/static/src/app/store/pos_store.js).
