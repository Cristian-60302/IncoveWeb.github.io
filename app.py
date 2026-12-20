import os
from datetime import datetime, timedelta
from decimal import Decimal
from flask import Flask, jsonify, render_template, request
from dotenv import load_dotenv
import psycopg
from psycopg.rows import dict_row

load_dotenv()

app = Flask(__name__)
NEON_URL = os.getenv("NEON_DATABASE_URL", "").strip()
CAJA_MOVIL = os.getenv("NOMBRE_CAJA", "CAJA_MOVIL").strip()


def get_pg_conn():
    if not NEON_URL:
        raise RuntimeError("Falta NEON_DATABASE_URL en el archivo .env")
    return psycopg.connect(NEON_URL, row_factory=dict_row, connect_timeout=10)


def next_id(cur, tabla: str, caja: str) -> int:
    cur.execute(
        f"SELECT COALESCE(MAX(id), 0) + 1 AS sig FROM {tabla} WHERE caja_origen = %s",
        (caja,),
    )
    return cur.fetchone()["sig"]


def clean_num(row: dict, keys: tuple) -> dict:
    for k in keys:
        if k in row and isinstance(row[k], Decimal):
            row[k] = float(row[k])
    return row


@app.route("/")
def home():
    return render_template("index.html")


# ========================
# CATEGORÍAS Y PRODUCTOS
# ========================
@app.route("/api/categorias", methods=["GET"])
def listar_categorias():
    try:
        with get_pg_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT caja_origen, id, nombre, descripcion FROM categorias ORDER BY nombre ASC")
            return jsonify({"ok": True, "categorias": cur.fetchall()})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/productos", methods=["GET"])
def listar_productos():
    q = request.args.get("q", "").strip()
    try:
        with get_pg_conn() as conn, conn.cursor() as cur:
            base_sql = """
                SELECT p.caja_origen, p.id, p.codigo_barras, p.nombre, p.unidad_medida,
                       p.factor_empaque, p.costo_compra, p.precio_venta, p.stock_actual,
                       p.stock_minimo, p.id_categoria, c.nombre AS categoria_nombre
                FROM productos p
                LEFT JOIN categorias c ON p.id_categoria = c.id AND p.caja_origen = c.caja_origen
                WHERE p.activo = 1
            """
            if q:
                like = f"%{q}%"
                cur.execute(
                    base_sql + " AND (p.nombre ILIKE %s OR COALESCE(p.codigo_barras, '') ILIKE %s) ORDER BY p.nombre ASC",
                    (like, like),
                )
            else:
                cur.execute(base_sql + " ORDER BY p.nombre ASC")
            filas = [
                clean_num(f, ("factor_empaque", "costo_compra", "precio_venta", "stock_actual", "stock_minimo"))
                for f in cur.fetchall()
            ]
            return jsonify({"ok": True, "productos": filas})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/productos", methods=["POST"])
def guardar_producto():
    d = request.get_json(silent=True) or {}
    nombre = (d.get("nombre") or "").strip()
    if not nombre:
        return jsonify({"ok": False, "error": "El nombre es obligatorio"}), 400

    try:
        factor = float(d.get("factor_empaque") or 1.0)
        costo = float(d.get("costo_compra") or 0.0)
        precio = float(d.get("precio_venta") or 0.0)
        stock = float(d.get("stock_actual") or 0.0)
        minimo = float(d.get("stock_minimo") or 5.0)
        if factor <= 0 or costo < 0 or precio < 0 or minimo < 0:
            return jsonify({"ok": False, "error": "Valores numéricos inválidos"}), 400
    except ValueError:
        return jsonify({"ok": False, "error": "Revisa los campos numéricos"}), 400

    codigo = (d.get("codigo_barras") or "").strip() or None
    unidad = (d.get("unidad_medida") or "UND").strip().upper()
    id_categoria = d.get("id_categoria") or None
    prod_id = d.get("id")
    prod_caja = d.get("caja_origen")

    try:
        with get_pg_conn() as conn, conn.cursor() as cur:
            if prod_id and prod_caja:
                cur.execute(
                    """
                    UPDATE productos
                    SET codigo_barras=%s, nombre=%s, unidad_medida=%s, factor_empaque=%s,
                        costo_compra=%s, precio_venta=%s, stock_actual=%s, stock_minimo=%s,
                        id_categoria=%s, updated_at=NOW()
                    WHERE caja_origen=%s AND id=%s
                    """,
                    (codigo, nombre, unidad, factor, costo, precio, stock, minimo, id_categoria, prod_caja, prod_id),
                )
            else:
                new_id = next_id(cur, "productos", CAJA_MOVIL)
                cur.execute(
                    """
                    INSERT INTO productos (
                        caja_origen, id, codigo_barras, nombre, unidad_medida, factor_empaque,
                        costo_compra, precio_venta, stock_actual, stock_minimo, activo, id_categoria, updated_at
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1,%s,NOW())
                    """,
                    (CAJA_MOVIL, new_id, codigo, nombre, unidad, factor, costo, precio, stock, minimo, id_categoria),
                )
            conn.commit()
        return jsonify({"ok": True})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


# ========================
# CLIENTES Y ABONOS
# ========================
@app.route("/api/clientes", methods=["GET"])
def listar_clientes():
    q = request.args.get("q", "").strip()
    try:
        with get_pg_conn() as conn, conn.cursor() as cur:
            if q:
                like = f"%{q}%"
                cur.execute(
                    """
                    SELECT caja_origen, id, documento, nombre, telefono, direccion,
                           descuento_pct, cupo_credito, saldo_deuda
                    FROM clientes
                    WHERE activo = 1 AND (nombre ILIKE %s OR documento ILIKE %s)
                    ORDER BY saldo_deuda DESC, nombre ASC
                    """,
                    (like, like),
                )
            else:
                cur.execute(
                    """
                    SELECT caja_origen, id, documento, nombre, telefono, direccion,
                           descuento_pct, cupo_credito, saldo_deuda
                    FROM clientes
                    WHERE activo = 1
                    ORDER BY saldo_deuda DESC, nombre ASC
                    """
                )
            filas = [clean_num(f, ("descuento_pct", "cupo_credito", "saldo_deuda")) for f in cur.fetchall()]
            return jsonify({"ok": True, "clientes": filas})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/clientes", methods=["POST"])
def guardar_cliente():
    d = request.get_json(silent=True) or {}
    doc = (d.get("documento") or "").strip()
    nombre = (d.get("nombre") or "").strip()
    if not doc or not nombre:
        return jsonify({"ok": False, "error": "Cédula/NIT y nombre son obligatorios"}), 400

    try:
        desc = float(d.get("descuento_pct") or 0.0)
        cupo = float(d.get("cupo_credito") or 0.0)
        if not (0 <= desc <= 100) or cupo < 0:
            return jsonify({"ok": False, "error": "Descuento (0-100) o cupo inválido"}), 400
    except ValueError:
        return jsonify({"ok": False, "error": "Descuento y cupo deben ser numéricos"}), 400

    tel = (d.get("telefono") or "").strip() or None
    direccion = (d.get("direccion") or "").strip() or None
    cli_id = d.get("id")
    cli_caja = d.get("caja_origen")

    try:
        with get_pg_conn() as conn, conn.cursor() as cur:
            if cli_id and cli_caja:
                cur.execute(
                    """
                    UPDATE clientes
                    SET documento=%s, nombre=%s, telefono=%s, direccion=%s,
                        descuento_pct=%s, cupo_credito=%s, updated_at=NOW()
                    WHERE caja_origen=%s AND id=%s
                    """,
                    (doc, nombre, tel, direccion, desc, cupo, cli_caja, cli_id),
                )
            else:
                new_id = next_id(cur, "clientes", CAJA_MOVIL)
                cur.execute(
                    """
                    INSERT INTO clientes (
                        caja_origen, id, documento, nombre, telefono, direccion,
                        descuento_pct, cupo_credito, saldo_deuda, activo, updated_at
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,0,1,NOW())
                    """,
                    (CAJA_MOVIL, new_id, doc, nombre, tel, direccion, desc, cupo),
                )
            conn.commit()
        return jsonify({"ok": True})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/abonos", methods=["POST"])
def registrar_abono():
    data = request.get_json(silent=True) or {}
    id_cliente = data.get("id_cliente")
    cliente_caja = data.get("cliente_caja")
    monto = float(data.get("monto") or 0)
    metodo_pago = (data.get("metodo_pago") or "EFECTIVO").strip()
    obs = (data.get("observacion") or "").strip() or None

    if not id_cliente or monto <= 0:
        return jsonify({"ok": False, "error": "Cliente y monto mayor a 0 son obligatorios"}), 400

    try:
        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_pg_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT saldo_deuda FROM clientes WHERE caja_origen = %s AND id = %s",
                (cliente_caja, id_cliente),
            )
            cli = cur.fetchone()
            if not cli:
                return jsonify({"ok": False, "error": "Cliente no encontrado"}), 404
            deuda = float(cli["saldo_deuda"])
            if monto > deuda:
                return jsonify({"ok": False, "error": f"El abono supera la deuda (${deuda:,.0f})"}), 400

            abono_id = next_id(cur, "abonos_credito", CAJA_MOVIL)
            cur.execute(
                """
                INSERT INTO abonos_credito (caja_origen, id, id_cliente, fecha, monto, metodo_pago, observacion)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                """,
                (CAJA_MOVIL, abono_id, id_cliente, ahora, monto, metodo_pago, obs),
            )
            nuevo_saldo = round(deuda - monto, 2)
            cur.execute(
                "UPDATE clientes SET saldo_deuda=%s, updated_at=NOW() WHERE caja_origen=%s AND id=%s",
                (nuevo_saldo, cliente_caja, id_cliente),
            )
            conn.commit()
        return jsonify({"ok": True, "nuevo_saldo": nuevo_saldo})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


# ========================
# VENTAS (POS)
# ========================
@app.route("/api/ventas", methods=["POST"])
def registrar_venta():
    data = request.get_json(silent=True) or {}
    items = data.get("items", [])
    tipo_pago = (data.get("tipo_pago") or "CONTADO").upper()
    id_cliente = data.get("id_cliente")
    cliente_caja = data.get("cliente_caja")
    monto_recibido = float(data.get("monto_recibido") or 0)
    observacion = (data.get("observacion") or "").strip() or None

    if not items:
        return jsonify({"ok": False, "error": "El carrito está vacío"}), 400
    if tipo_pago not in ("CONTADO", "TRANSFERENCIA", "CREDITO"):
        return jsonify({"ok": False, "error": "Tipo de pago inválido"}), 400
    if tipo_pago == "CREDITO" and not id_cliente:
        return jsonify({"ok": False, "error": "Selecciona un cliente para ventas a crédito"}), 400

    for it in items:
        if float(it.get("cantidad", 0)) <= 0 or float(it.get("precio_aplicado", -1)) < 0:
            return jsonify({"ok": False, "error": "Cantidades o precios inválidos"}), 400

    try:
        subtotal = sum(float(i["cantidad"]) * float(i["precio_lista"]) for i in items)
        total = sum(float(i["cantidad"]) * float(i["precio_aplicado"]) for i in items)
        descuento_total = max(0.0, subtotal - total)
        cambio = max(0.0, monto_recibido - total) if tipo_pago != "CREDITO" and monto_recibido >= total else 0.0
        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        numero_factura = f"WEB-{datetime.now().strftime('%Y%m%d-%H%M%S')}"

        with get_pg_conn() as conn, conn.cursor() as cur:
            if tipo_pago == "CREDITO":
                cur.execute(
                    "SELECT cupo_credito, saldo_deuda FROM clientes WHERE caja_origen = %s AND id = %s",
                    (cliente_caja, id_cliente),
                )
                cli = cur.fetchone()
                if not cli:
                    return jsonify({"ok": False, "error": "Cliente no encontrado"}), 404
                disponible = float(cli["cupo_credito"]) - float(cli["saldo_deuda"])
                if total > disponible:
                    return jsonify({"ok": False, "error": f"Cupo insuficiente. Disponible: ${disponible:,.0f}"}), 400

            venta_id = next_id(cur, "ventas", CAJA_MOVIL)
            cur.execute(
                """
                INSERT INTO ventas (
                    caja_origen, id, numero_factura, fecha, id_cliente, tipo_pago,
                    subtotal, descuento_total, total, monto_recibido, cambio, estado, observacion
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'COMPLETADA',%s)
                """,
                (
                    CAJA_MOVIL, venta_id, numero_factura, ahora, id_cliente, tipo_pago,
                    subtotal, descuento_total, total,
                    monto_recibido if monto_recibido > 0 else total, cambio, observacion,
                ),
            )

            for item in items:
                det_id = next_id(cur, "detalle_ventas", CAJA_MOVIL)
                cant = float(item["cantidad"])
                p_lista = float(item["precio_lista"])
                p_apl = float(item["precio_aplicado"])
                sub = cant * p_apl

                cur.execute(
                    "SELECT costo_compra, stock_actual FROM productos WHERE caja_origen=%s AND id=%s",
                    (item["producto_caja"], item["id_producto"]),
                )
                prod_db = cur.fetchone()
                costo_real = float(prod_db["costo_compra"]) if prod_db else 0.0

                cur.execute(
                    """
                    INSERT INTO detalle_ventas (
                        caja_origen, id, id_venta, id_producto, cantidad,
                        precio_lista, precio_unitario_aplicado, costo_unitario_momento, subtotal
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (CAJA_MOVIL, det_id, venta_id, item["id_producto"], cant, p_lista, p_apl, costo_real, sub),
                )
                cur.execute(
                    """
                    UPDATE productos
                    SET stock_actual = ROUND((stock_actual - %s)::numeric, 3), updated_at = NOW()
                    WHERE caja_origen = %s AND id = %s
                    """,
                    (cant, item["producto_caja"], item["id_producto"]),
                )

            if tipo_pago == "CREDITO":
                cur.execute(
                    """
                    UPDATE clientes
                    SET saldo_deuda = ROUND((saldo_deuda + %s)::numeric, 2), updated_at = NOW()
                    WHERE caja_origen = %s AND id = %s
                    """,
                    (total, cliente_caja, id_cliente),
                )

            conn.commit()
        return jsonify({"ok": True, "numero_factura": numero_factura, "total": total, "cambio": cambio})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


# ========================
# COTIZACIONES
# ========================
@app.route("/api/cotizaciones", methods=["GET"])
def listar_cotizaciones():
    try:
        with get_pg_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT caja_origen, id, numero_cotizacion, fecha, fecha_vencimiento,
                       cliente_nombre_libre, total, estado, observacion
                FROM cotizaciones
                ORDER BY fecha DESC
                LIMIT 40
                """
            )
            filas = cur.fetchall()
            for f in filas:
                f["total"] = float(f["total"])
                f["fecha"] = str(f["fecha"])
                f["fecha_vencimiento"] = str(f["fecha_vencimiento"])
            return jsonify({"ok": True, "cotizaciones": filas})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/cotizaciones", methods=["POST"])
def crear_cotizacion():
    d = request.get_json(silent=True) or {}
    items = d.get("items", [])
    if not items:
        return jsonify({"ok": False, "error": "Agrega materiales a la cotización"}), 400

    nombre_cli = (d.get("cliente_nombre") or "CLIENTE GENERAL").strip()
    dias = int(d.get("dias_validez") or 8)
    obs = (d.get("observacion") or "").strip() or None
    ahora = datetime.now()
    fecha_str = ahora.strftime("%Y-%m-%d %H:%M:%S")
    vence_str = (ahora + timedelta(days=dias)).strftime("%Y-%m-%d")
    num_cot = f"COT-{ahora.strftime('%Y%m%d-%H%M%S')}"
    total = round(sum(float(i["cantidad"]) * float(i["precio_aplicado"]) for i in items), 2)

    try:
        with get_pg_conn() as conn, conn.cursor() as cur:
            cot_id = next_id(cur, "cotizaciones", CAJA_MOVIL)
            cur.execute(
                """
                INSERT INTO cotizaciones (
                    caja_origen, id, numero_cotizacion, fecha, fecha_vencimiento,
                    id_cliente, cliente_nombre_libre, total, estado, observacion
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'PENDIENTE',%s)
                """,
                (CAJA_MOVIL, cot_id, num_cot, fecha_str, vence_str, d.get("id_cliente"), nombre_cli, total, obs),
            )
            for it in items:
                det_id = next_id(cur, "detalle_cotizaciones", CAJA_MOVIL)
                cant = float(it["cantidad"])
                pu = float(it["precio_aplicado"])
                cur.execute(
                    """
                    INSERT INTO detalle_cotizaciones (
                        caja_origen, id, id_cotizacion, id_producto, cantidad, precio_unitario, subtotal
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (CAJA_MOVIL, det_id, cot_id, it["id_producto"], cant, pu, round(cant * pu, 2)),
                )
            conn.commit()
        return jsonify({"ok": True, "numero_cotizacion": num_cot, "total": total})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


# ========================
# COMPRAS Y CIERRE DE CAJA
# ========================
@app.route("/api/compras", methods=["POST"])
def registrar_compra():
    d = request.get_json(silent=True) or {}
    proveedor = (d.get("proveedor") or "").strip()
    remision = (d.get("numero_remision") or "").strip() or None
    items = d.get("items", [])
    if not proveedor or not items:
        return jsonify({"ok": False, "error": "Proveedor y al menos un material son obligatorios"}), 400

    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    total = round(sum(float(i["cantidad"]) * float(i["costo_unitario"]) for i in items), 2)

    try:
        with get_pg_conn() as conn, conn.cursor() as cur:
            comp_id = next_id(cur, "compras_proveedores", CAJA_MOVIL)
            cur.execute(
                """
                INSERT INTO compras_proveedores (caja_origen, id, fecha, proveedor, numero_remision, total)
                VALUES (%s,%s,%s,%s,%s,%s)
                """,
                (CAJA_MOVIL, comp_id, ahora, proveedor, remision, total),
            )
            for it in items:
                det_id = next_id(cur, "detalle_compras", CAJA_MOVIL)
                cant = float(it["cantidad"])
                costo = float(it["costo_unitario"])
                cur.execute(
                    """
                    INSERT INTO detalle_compras (caja_origen, id, id_compra, id_producto, cantidad, costo_unitario, subtotal)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (CAJA_MOVIL, det_id, comp_id, it["id_producto"], cant, costo, round(cant * costo, 2)),
                )
                cur.execute(
                    """
                    UPDATE productos
                    SET stock_actual = ROUND((stock_actual + %s)::numeric, 3),
                        costo_compra = %s, updated_at = NOW()
                    WHERE caja_origen = %s AND id = %s
                    """,
                    (cant, costo, it["producto_caja"], it["id_producto"]),
                )
            conn.commit()
        return jsonify({"ok": True, "total": total})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/caja/resumen", methods=["GET"])
def resumen_caja():
    hoy = datetime.now().strftime("%Y-%m-%d")
    try:
        with get_pg_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT numero_factura, fecha, tipo_pago, total, caja_origen
                FROM ventas
                WHERE fecha::date = %s AND estado = 'COMPLETADA'
                ORDER BY fecha DESC
                """,
                (hoy,),
            )
            ventas = cur.fetchall()
            for v in ventas:
                v["total"] = float(v["total"])
                v["fecha"] = str(v["fecha"])

            cur.execute(
                "SELECT COALESCE(SUM(monto), 0) AS total FROM abonos_credito WHERE fecha::date = %s AND metodo_pago = 'EFECTIVO'",
                (hoy,),
            )
            abonos_efectivo = float(cur.fetchone()["total"])

            cur.execute(
                "SELECT COALESCE(SUM(monto), 0) AS total FROM abonos_credito WHERE fecha::date = %s",
                (hoy,),
            )
            abonos_total = float(cur.fetchone()["total"])

            cur.execute(
                """
                SELECT COALESCE(SUM((dv.precio_unitario_aplicado - dv.costo_unitario_momento) * dv.cantidad), 0) AS util
                FROM detalle_ventas dv
                JOIN ventas v ON dv.id_venta = v.id AND dv.caja_origen = v.caja_origen
                WHERE v.fecha::date = %s AND v.estado = 'COMPLETADA'
                """,
                (hoy,),
            )
            utilidad = float(cur.fetchone()["util"])

        contado = sum(v["total"] for v in ventas if v["tipo_pago"] == "CONTADO")
        transf = sum(v["total"] for v in ventas if v["tipo_pago"] == "TRANSFERENCIA")
        credito = sum(v["total"] for v in ventas if v["tipo_pago"] == "CREDITO")
        return jsonify({
            "ok": True,
            "fecha": hoy,
            "contado": contado,
            "transferencia": transf,
            "credito": credito,
            "abonos_efectivo": abonos_efectivo,
            "abonos_total": abonos_total,
            "efectivo_fisico": contado + abonos_efectivo,
            "utilidad": utilidad,
            "ventas": ventas,
        })
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
