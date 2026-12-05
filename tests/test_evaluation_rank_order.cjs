const assert=require('node:assert/strict');
const {rankEvaluationRows:rank}=require('../static/technician_evaluation.js');
const row=(id,sa,sto,score,complete=false,ps=50,time=null)=>({id,name:'Teknisi '+id,nik:'N'+id,sa,sto,final:score,attainment:ps,punctuality_score:time,incomplete:!complete,rank:99});
const source=[row(1,'PLK','KSO',67,true),row(2,'PLK','PLK',79),row(3,'MTW','MTW',90),row(4,'PLK','PLK',76),row(5,'PLK','KSO',8,true)];
assert.deepEqual(rank(source).map(r=>r.id),[3,2,4,1,5]);
assert.deepEqual(rank(source,{sa:'PLK'}).map(r=>[r.id,r.rank]),[[2,1],[4,2],[1,3],[5,4]]);
assert.deepEqual(rank(source,{sa:'PLK',sto:'KSO'}).map(r=>[r.id,r.rank]),[[1,1],[5,2]]);
assert.deepEqual(rank(source,{search:'n4'}).map(r=>r.rank),[1]);
assert.deepEqual(rank(source,{sa:'missing'}),[]);
assert.equal(source[0].rank,99); // Filtering never overwrites the full dataset.
const ties=[row(1,'A','X',80,false,60,100),row(2,'A','X',80,true,60,100),row(3,'A','X',80,false,55,100)];
assert.deepEqual(rank(ties).map(r=>r.rank),[1,1,3]);
assert.deepEqual(rank([row(1,'A','X',80,false,60,null),row(2,'A','X',80,true,60,0)]).map(r=>r.id),[2,1]);
console.log('DYNAMIC_RANK_TESTS_OK: score order, SA/STO/search filters, ties, missing data, immutable source');
