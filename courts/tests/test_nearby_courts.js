const assert = require("node:assert/strict");
const {distanceKm, rank, directions} = require("../../static/js/nearby_courts.js");
assert.equal(distanceKm(0, 0, 0, 0), 0);
assert.ok(Math.abs(distanceKm(0, 0, 0, 1) - 111.195) < 0.01);
assert.ok(distanceKm(0, 179.99, 0, -179.99) < 3);
assert.ok(Number.isFinite(distanceKm(0, 0, 0, 180)));
const venues = [
    {id: 3, latitude: 0, longitude: 0.3},
    {id: 2, latitude: 0, longitude: 0.04},
    {id: 1, latitude: 0, longitude: 0.01},
    {id: 4, latitude: null, longitude: 0},
];
assert.deepEqual(rank(venues, 0, 0, 5).inside.map(v => v.id), [1, 2]);
assert.deepEqual(rank(venues, 0, 0, 50).inside.map(v => v.id), [1, 2, 3]);
assert.equal(rank(venues, 0, 0, 0.5).nearestOutside.id, 1);
assert.equal(rank([], 0, 0, 25).nearestOutside, null);
assert.deepEqual(rank(venues, NaN, 0, 25).inside, []);
assert.equal(directions(venues[0]), "https://www.google.com/maps/dir/?api=1&destination=0%2C0.3");
console.log("Nearby courts distance, radius, nearest outside and directions tests passed");
