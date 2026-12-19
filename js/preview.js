function previewTeamAddress() {
    for (const input of document.querySelectorAll('input[data-alias-domain]')) {
        const preview = document.createElement('small');
        preview.setAttribute('aria-live', 'polite');
        input.after(preview);
        const data = input.dataset;
        const reserved = new Set(data.aliasReserved.split(' '));
        function update() {
            const name = input.value.toLowerCase();
            const address = name + '@' + data.aliasDomain;
            const valid = /^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$/.test(input.value)
                && !reserved.has(name) && address.length <= 100;
            preview.textContent = !name ? '' : valid ? data.aliasPreview + ' ' + address : data.aliasInvalid;
        }
        input.addEventListener('input', update);
        update();
    }
}
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', previewTeamAddress, {once: true});
} else {
    previewTeamAddress();
}
