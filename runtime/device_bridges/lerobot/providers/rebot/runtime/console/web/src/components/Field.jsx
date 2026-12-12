import {cloneElement,useId} from 'react';

export default function Field({label,children,hint}) {
 const id=useId();
 return <div className="field">
  <label htmlFor={id}>{label}</label>
  <div>
   {cloneElement(children,{id,'aria-describedby':hint?`${id}-hint`:undefined})}
   {hint&&<small id={`${id}-hint`}>{hint}</small>}
  </div>
 </div>;
}
