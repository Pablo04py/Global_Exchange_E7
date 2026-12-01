(function () {
  function limpiarYFormatear(rawValue, desdeBackend) {
    if (!rawValue) return '';

    let valor = String(rawValue).trim();

    // Si viene precargado desde Django (ej. "1000000.0000" o "109.6914"),
    // convertimos el punto decimal inglés a coma antes de formatear.
    const esFormatoMiles = /^\d{1,3}(\.\d{3})+(,\d*)?$/.test(valor);
    if (desdeBackend && !esFormatoMiles && valor.includes('.') && !valor.includes(',')) {
      const partes = valor.split('.');
      if (partes.length === 2) {
        const decLimpio = partes[1].replace(/0+$/, '');
        valor = decLimpio ? `${partes[0]},${decLimpio}` : partes[0];
      }
    }

    // Permitir solo dígitos y coma decimal
    valor = valor.replace(/[^\d,]/g, '');
    if (!valor) return '';

    const primeraComa = valor.indexOf(',');
    let parteEntera = primeraComa >= 0 ? valor.slice(0, primeraComa) : valor;
    let parteDecimal = primeraComa >= 0 ? valor.slice(primeraComa + 1).replace(/,/g, '') : '';

    // Evitar ceros a la izquierda innecesarios (ej. "005" -> "5", pero permitir "0,5")
    parteEntera = parteEntera.replace(/^0+(?=\d)/, '');
    if (parteEntera === '' && primeraComa >= 0) {
      parteEntera = '0';
    }

    const enteraFormateada = parteEntera.replace(/\B(?=(\d{3})+(?!\d))/g, '.');

    if (primeraComa >= 0) {
      return `${enteraFormateada},${parteDecimal.slice(0, 4)}`;
    }
    return enteraFormateada;
  }

  function contarCaracteresSignificativos(texto, posicionCursor) {
    let count = 0;
    for (let i = 0; i < posicionCursor && i < texto.length; i++) {
      if (/[\d,]/.test(texto[i])) {
        count++;
      }
    }
    return count;
  }

  function calcularNuevaPosicion(textoFormateado, significativosObjetivo) {
    if (significativosObjetivo <= 0) return 0;
    let count = 0;
    for (let i = 0; i < textoFormateado.length; i++) {
      if (/[\d,]/.test(textoFormateado[i])) {
        count++;
      }
      if (count >= significativosObjetivo) {
        return i + 1;
      }
    }
    return textoFormateado.length;
  }

  function inicializarInputMiles(input) {
    if (input.dataset.milesReady === '1') return;
    input.dataset.milesReady = '1';

    if (input.value) {
      input.value = limpiarYFormatear(input.value, true);
    }

    input.addEventListener('input', function () {
      const cursorActual = input.selectionStart ?? input.value.length;
      const significativos = contarCaracteresSignificativos(input.value, cursorActual);
      const formateado = limpiarYFormatear(input.value, false);

      input.value = formateado;

      const nuevaPos = calcularNuevaPosicion(formateado, significativos);
      if (typeof input.setSelectionRange === 'function') {
        input.setSelectionRange(nuevaPos, nuevaPos);
      }
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('input[data-format-miles="true"]').forEach(inicializarInputMiles);
  });
})();