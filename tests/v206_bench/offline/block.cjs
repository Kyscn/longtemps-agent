require("node:net").Socket.prototype.connect=()=>{throw Error("offline")};
