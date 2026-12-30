/*---------------------------------------------------------------------------*\
    Cylinder Wake benchmark - synchronous CFD <-> controller interface
\*---------------------------------------------------------------------------*/

#include "cwbControlInterface.H"
#include "addToRunTimeSelectionTable.H"
#include "volFields.H"
#include "surfaceFields.H"
#include "fvcGrad.H"
#include "interpolationCellPoint.H"
#include "IOdictionary.H"
#include "OSspecific.H"
#include <iomanip>
#include <sstream>

namespace Foam
{
namespace functionObjects
{
    defineTypeNameAndDebug(cwbControlInterface, 0);
    addToRunTimeSelectionTable(functionObject, cwbControlInterface, dictionary);
}
}


// * * * * * * * * * * * * * Private Member Functions  * * * * * * * * * * * //

Foam::scalar Foam::functionObjects::cwbControlInterface::alphaAt
(
    const scalar t
) const
{
    if (t1_ <= t0_ || t >= t1_)
    {
        return alpha1_;
    }
    if (t <= t0_)
    {
        return alpha0_;
    }
    return alpha0_ + (alpha1_ - alpha0_)*(t - t0_)/(t1_ - t0_);
}


void Foam::functionObjects::cwbControlInterface::findCells()
{
    probeCells_.setSize(probes_.size());
    forAll(probes_, i)
    {
        probeCells_[i] = mesh_.findCell(probes_[i]);
        if (probeCells_[i] < 0)
        {
            FatalErrorInFunction
                << "velocity probe " << probes_[i] << " is outside the mesh"
                << exit(FatalError);
        }
    }
    tapCells_.setSize(taps_.size());
    forAll(taps_, i)
    {
        tapCells_[i] = mesh_.findCell(taps_[i]);
        if (tapCells_[i] < 0)
        {
            FatalErrorInFunction
                << "pressure tap " << taps_[i] << " is outside the mesh"
                << exit(FatalError);
        }
    }
}


void Foam::functionObjects::cwbControlInterface::openPipes()
{
    if (obs_ || mode_ != "fifo")
    {
        return;
    }
    // Opening a FIFO blocks until the controller host opens the other end
    obs_.reset(new std::ofstream(obsPipe_.c_str()));
    act_.reset(new std::ifstream(actPipe_.c_str()));
    if (!obs_->good() || !act_->good())
    {
        FatalErrorInFunction
            << "cannot open controller pipes " << obsPipe_ << " / " << actPipe_
            << exit(FatalError);
    }
}


void Foam::functionObjects::cwbControlInterface::calcForce
(
    vector& F,
    vector& M
) const
{
    const volVectorField& U = lookupObject<volVectorField>("U");
    const volScalarField& p = lookupObject<volScalarField>("p");
    const dictionary& props =
        lookupObject<IOdictionary>("physicalProperties");
    const dimensionedScalar nu("nu", dimKinematicViscosity, props.lookup("nu"));

    const tmp<volTensorField> tgradU(fvc::grad(U));
    const vectorField& Sf = mesh_.Sf().boundaryField()[patchi_];
    const vectorField& Cf = mesh_.C().boundaryField()[patchi_];

    // Same definitions as the forces function object (pRef = 0)
    const vectorField fP(rho_*Sf*p.boundaryField()[patchi_]);
    const symmTensorField devTau
    (
        -rho_*nu.value()*dev(twoSymm(tgradU().boundaryField()[patchi_]))
    );
    const vectorField fV(Sf & devTau);

    F = sum(fP + fV);
    M = sum((Cf - origin_) ^ (fP + fV));
}


Foam::scalar Foam::functionObjects::cwbControlInterface::command
(
    const scalar t
)
{
    if (mode_ == "function")
    {
        return alphaCommand_->value(t);
    }

    openPipes();

    const volVectorField& U = lookupObject<volVectorField>("U");
    const volScalarField& p = lookupObject<volScalarField>("p");
    const interpolationCellPoint<vector> iU(U);
    const interpolationCellPoint<scalar> ip(p);

    vector F, M;
    calcForce(F, M);

    std::ostringstream os;
    os << std::setprecision(15) << "OBS " << nCommands_ << ' ' << t << ' '
       << alphaAt(t);
    forAll(probes_, i)
    {
        const vector u = iU.interpolate(probes_[i], probeCells_[i]);
        os << ' ' << u.x() << ' ' << u.y();
    }
    forAll(taps_, i)
    {
        os << ' ' << rho_*ip.interpolate(taps_[i], tapCells_[i]);
    }
    os << ' ' << F.x() << ' ' << F.y() << ' ' << M.z() << '\n';

    (*obs_) << os.str();
    obs_->flush();

    std::string line;
    if (!std::getline(*act_, line))
    {
        FatalErrorInFunction
            << "controller closed the action pipe at t = " << t
            << exit(FatalError);
    }
    std::istringstream is(line);
    std::string tag;
    is >> tag;
    if (tag == "STOP")
    {
        stopped_ = true;
        return alphaAt(t);
    }
    double a = 0;
    if (tag != "ACT" || !(is >> a) || !std::isfinite(a))
    {
        FatalErrorInFunction
            << "malformed controller reply '" << line << "' at t = " << t
            << exit(FatalError);
    }
    return a;
}


void Foam::functionObjects::cwbControlInterface::readState()
{
    typeIOobject<IOdictionary> io
    (
        "cwbControlState",
        time_.name(),
        "uniform",
        mesh_,
        IOobject::READ_IF_PRESENT,
        IOobject::NO_WRITE,
        false
    );
    if (io.headerOk())
    {
        IOdictionary state(io);
        alpha0_ = state.lookup<scalar>("alpha0");
        alpha1_ = state.lookup<scalar>("alpha1");
        t0_ = state.lookup<scalar>("t0");
        t1_ = state.lookup<scalar>("t1");
        Info<< type() << ": restored actuator state alpha = "
            << alphaAt(time_.value()) << endl;
    }
}


// * * * * * * * * * * * * * * * * Constructors  * * * * * * * * * * * * * * //

Foam::functionObjects::cwbControlInterface::cwbControlInterface
(
    const word& name,
    const Time& runTime,
    const dictionary& dict
)
:
    fvMeshFunctionObject(name, runTime, dict),
    patchi_(-1),
    omegaPerAlpha_(0),
    interval_(1),
    start_(0),
    rho_(1),
    alpha0_(0),
    alpha1_(0),
    t0_(0),
    t1_(0),
    startIndex_(-1),
    nCommands_(0),
    stopped_(false),
    omegaFieldPtr_(nullptr)
{
    if (Pstream::parRun())
    {
        FatalErrorInFunction
            << "cwbControlInterface supports serial runs only"
            << exit(FatalError);
    }

    read(dict);
    readState();

    omegaFieldPtr_ = new uniformDimensionedScalarField
    (
        IOobject
        (
            "cwbOmega",
            time_.name(),
            mesh_,
            IOobject::NO_READ,
            IOobject::NO_WRITE
        ),
        dimensionedScalar(dimless/dimTime, omegaPerAlpha_*alphaAt(time_.value()))
    );
    omegaFieldPtr_->store();

    const fileName dir
    (
        time_.globalPath()/"postProcessing"/name/time_.name()
    );
    mkDir(dir);
    actuationLog_.reset(new OFstream(dir/"actuation.dat"));
    actuationLog_()
        << "# t [s]  alpha_applied [-]  omega [rad/s]  command_index" << nl;
    actuationLog_().precision(15);
}


Foam::functionObjects::cwbControlInterface::~cwbControlInterface()
{}


// * * * * * * * * * * * * * * * Member Functions  * * * * * * * * * * * * * //

bool Foam::functionObjects::cwbControlInterface::read(const dictionary& dict)
{
    fvMeshFunctionObject::read(dict);

    patchName_ = dict.lookup<word>("patch");
    patchi_ = mesh_.boundaryMesh().findIndex(patchName_);
    if (patchi_ < 0)
    {
        FatalIOErrorInFunction(dict)
            << "unknown patch " << patchName_ << exit(FatalIOError);
    }
    origin_ = dict.lookup<vector>("origin");
    omegaPerAlpha_ = dict.lookup<scalar>("omegaPerAlpha");
    interval_ = dict.lookup<label>("controlInterval");
    start_ = dict.lookup<scalar>("controlStart");
    rho_ = dict.lookup<scalar>("rho");
    mode_ = dict.lookupOrDefault<word>("mode", "fifo");
    if (mode_ == "fifo")
    {
        obsPipe_ = dict.lookup<fileName>("obsPipe");
        actPipe_ = dict.lookup<fileName>("actPipe");
    }
    else if (mode_ == "function")
    {
        alphaCommand_ = Function1<scalar>::New("alphaCommand", dimTime, dimless, dict);
    }
    else
    {
        FatalIOErrorInFunction(dict)
            << "mode must be fifo or function" << exit(FatalIOError);
    }
    probes_ = dict.lookup<List<point>>("velocityProbes");
    taps_ = dict.lookup<List<point>>("pressureTaps");
    if (interval_ < 1)
    {
        FatalIOErrorInFunction(dict)
            << "controlInterval must be >= 1" << exit(FatalIOError);
    }
    findCells();

    return true;
}


Foam::wordList Foam::functionObjects::cwbControlInterface::fields() const
{
    return wordList{"U", "p"};
}


bool Foam::functionObjects::cwbControlInterface::execute()
{
    const scalar t = time_.value();
    const scalar dt = time_.deltaTValue();

    if (startIndex_ < 0)
    {
        startIndex_ = time_.timeIndex();
    }

    label cmdIndex = -1;
    if
    (
        !stopped_
     && t >= start_ - 0.5*dt
     && (time_.timeIndex() - startIndex_) % interval_ == 0
    )
    {
        const scalar aNow = alphaAt(t);
        const scalar aCmd = command(t);
        alpha0_ = aNow;
        alpha1_ = aCmd;
        t0_ = t;
        t1_ = t + interval_*dt;
        cmdIndex = nCommands_++;
    }

    // Angular velocity of the next time level
    const scalar tNext = t + dt;
    const scalar a = alphaAt(tNext);
    omegaFieldPtr_->value() = omegaPerAlpha_*a;

    actuationLog_()
        << tNext << ' ' << a << ' ' << omegaPerAlpha_*a << ' ' << cmdIndex
        << nl;

    return true;
}


bool Foam::functionObjects::cwbControlInterface::write()
{
    actuationLog_().flush();

    if (time_.writeTime())
    {
        IOdictionary state
        (
            IOobject
            (
                "cwbControlState",
                time_.name(),
                "uniform",
                mesh_,
                IOobject::NO_READ,
                IOobject::NO_WRITE,
                false
            )
        );
        state.add("alpha0", alpha0_);
        state.add("alpha1", alpha1_);
        state.add("t0", t0_);
        state.add("t1", t1_);
        state.add("nCommands", nCommands_);
        state.regIOobject::write();
    }
    return true;
}


bool Foam::functionObjects::cwbControlInterface::end()
{
    if (obs_)
    {
        (*obs_) << "END " << std::setprecision(15) << time_.value() << '\n';
        obs_->flush();
        obs_.reset();
        act_.reset();
    }
    actuationLog_().flush();
    return true;
}
