let packages = [];

WorkerScript.onMessage = message => {
    if (message.packages !== undefined) {
        packages = message.packages.map(app => ({
            app,
            text: (app.attribute + " " + (app.displayName || "") + " " + app.description).toLowerCase(),
            name: app.displayName || app.attribute
        }));
    }
    const query = message.query.toLowerCase();
    const pending = new Set(message.pending);
    const matches = packages.filter(({app, text}) => {
        if (message.mode === 1 && !app.installedApp
            && !(app.installedTool && (message.category === "Command-line tools" || query.length >= 2))) return false;
        if (message.mode === 2 && !pending.has(app.editOption || app.editSource || app.editAttribute || app.attribute)) return false;
        if (message.mode !== 2 && message.category !== "Featured" && app.category !== message.category) return false;
        if (query.length >= 2) return text.includes(query);
        return message.mode !== 0 || message.category !== "Featured" || app.featured;
    });
    matches.sort((a, b) => (a.app.attribute.toLowerCase() !== query) - (b.app.attribute.toLowerCase() !== query)
        || a.name.localeCompare(b.name));
    WorkerScript.sendMessage({id: message.id, count: matches.length, results: matches.slice(0, message.limit).map(p => p.app)});
};
