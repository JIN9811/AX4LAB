// Poll responses are fresh JSON objects even when no observable state changed.
// Keep the previous snapshot so idle polling does not rebuild the canvas.
function sameSnapshot(a,b) {
 if(Object.is(a,b))return true;
 if(!a||!b||typeof a!=='object'||typeof b!=='object'||Array.isArray(a)!==Array.isArray(b))return false;
 const keys=Object.keys(a);
 return keys.length===Object.keys(b).length&&keys.every(k=>Object.hasOwn(b,k)&&sameSnapshot(a[k],b[k]));
}
export const keepSnapshot=next=>previous=>sameSnapshot(previous,next)?previous:next;
