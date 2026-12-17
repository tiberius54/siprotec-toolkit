<?xml version="1.0" encoding="UTF-8"?>
<SCL xmlns="http://www.iec.ch/61850/2003/SCL" version="2007" revision="C">
  <Header id="LabStation" version="1" revision="2" toolID="test"/>
  <Communication><SubNetwork name="PB">
    <ConnectedAP iedName="PUB" apName="F">
      <GSE ldInst="LD1" cbName="GCB1"><Address><P type="MAC-Address">01-0C-CD-01-00-01</P><P type="APPID">0001</P></Address></GSE>
      <SMV ldInst="MU" cbName="SV1"><Address><P type="MAC-Address">01-0C-CD-01-00-01</P><P type="APPID">4001</P></Address></SMV>
    </ConnectedAP>
  </SubNetwork></Communication>
  <IED name="PUB" type="6MU85" manufacturer="SIEMENS" configVersion="V10">
    <AccessPoint name="F"><Server><LDevice inst="LD1"><LN0 lnClass="LLN0" inst="" uuid="u-pub-ld1">
      <DataSet name="DS1"><FCDA ldInst="LD1" lnClass="XCBR" lnInst="1" doName="Pos" daName="stVal" fc="ST"/></DataSet>
      <GSEControl name="GCB1" datSet="DS1" confRev="1" appID="PUB/LD1/GCB1"><IEDName>SUB</IEDName></GSEControl>
    </LN0></LDevice>
    <LDevice inst="MU"><LN0 lnClass="LLN0" inst="">
      <DataSet name="DS2"><FCDA ldInst="MU" prefix="I01A" lnClass="TCTR" lnInst="1" doName="AmpSv" daName="instMag.i" fc="MX"/></DataSet>
      <SampledValueControl name="SV1" datSet="DS2" confRev="1" smvID="SV1"/>
    </LN0></LDevice></Server></AccessPoint>
  </IED>
  <IED name="SUB" type="7SX85" manufacturer="SIEMENS" configVersion="V10">
    <AccessPoint name="F"><Server><LDevice inst="CB1"><LN0 lnClass="LLN0" inst=""><Inputs>
      <ExtRef desc="good" intAddr="a" iedName="PUB" ldInst="LD1" lnClass="XCBR" lnInst="1" doName="Pos" daName="stVal" serviceType="GOOSE" srcLDInst="LD1" srcLNClass="LLN0" srcCBName="GCB1"/>
      <ExtRef desc="wrong data" intAddr="b" iedName="PUB" ldInst="LD1" lnClass="XCBR" lnInst="1" doName="Pos" daName="q" serviceType="GOOSE" srcLDInst="LD1" srcLNClass="LLN0" srcCBName="GCB1"/>
      <ExtRef desc="sv" intAddr="c" iedName="PUB" ldInst="MU" prefix="I01A" lnClass="TCTR" lnInst="1" doName="AmpSv" daName="instMag.i" serviceType="SMV" srcLDInst="MU" srcLNClass="LLN0" srcCBName="SV1"/>
      <ExtRef desc="placeholder" intAddr="d" pServT="GOOSE"/>
    </Inputs></LN0></LDevice>
    <LDevice inst="ComSup"><LN0 lnClass="LLN0" inst=""/>
      <LN prefix="" lnClass="LGOS" inst="1"><DOI name="GoCBRef"><DAI name="setSrcRef"><Val>#UIDu-pub-ld1.GCB1</Val></DAI></DOI></LN>
      <LN prefix="" lnClass="LSVS" inst="1"><DOI name="SvCBRef"><DAI name="setSrcRef"><Val /></DAI></DOI></LN>
    </LDevice></Server></AccessPoint>
  </IED>
</SCL>
